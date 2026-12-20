#include "mfuzz.h"
#include <algorithm>
#include <cerrno>


// Utility: check if a process matching name exists (like pgrep -f)
inline bool process_exists(const std::string& name = "honggfuzz") 
{
    std::string cmd = "pgrep -f " + name + " > /dev/null 2>&1";
    return std::system(cmd.c_str()) == 0;
}

bool MFuzz::start_fuzzer(double max_time_budget)
{
    setenv("MFUZZ_QUEUE_POLICY", queue_policy.c_str(), 1);
    const std::string fuzzer_seed = std::to_string(random_seed);
    setenv("HFUZZ_RANDOM_SEED", fuzzer_seed.c_str(), 1);
    // Change directory to benchmark
    fs::path absPath = fs::absolute(bench_path);
    if (!fs::exists(absPath) || !fs::is_directory(absPath)) {
        std::cerr << "[MFuzz] Benchmark path does not exist or is not a directory: "
                  << absPath << "\n";
        return false;
    }

    if (chdir(absPath.c_str()) != 0) {
        std::perror("[MFuzz] chdir failed");
        return false;
    }

    // Init scheduler and set default driver
    scheduler = std::make_unique<Scheduler>(bench_path, session_path.string());
    auto configured_drivers = scheduler->getAllDrvIds();
    if (configured_drivers.empty()) {
        std::cerr << "[MFuzz] No configured drivers\n";
        return false;
    }
    if (schedule_policy == "random") {
        std::shuffle(configured_drivers.begin(), configured_drivers.end(), random_engine);
    }
    scheduled_drivers = configured_drivers;
    unsigned default_driver = scheduled_drivers.front();
    scheduler->setActiveDriver(default_driver, true);

    // Fuzz in/out directories
    auto [in_dir, out_dir] = init_fuzzDirectory();

    // Build honggfuzz command
    std::vector<std::string> args = {
        fuzzer,
        "-n", "1",
        "-X", session_path.string(),
        "-b", absPath.string(),
        "-i", in_dir.string(),
        "-o", out_dir.string(),
        "--timeout", "10",
        "--rlimit_rss", "2048",
        "-F", "10485760",
        "--", "fuzzPilot",
        "___FILE___"
    };

    // Export exact command for debugging
    try {
        std::string cmd_str;
        for (size_t i = 0; i < args.size(); ++i) {
            if (i) cmd_str += " ";
            cmd_str += UTIL::shell_quote(args[i]);
        }

        fs::path cmd_file = session_path / "hfuzz_cmd.txt";
        fs::path cwd_file = session_path / "cwd.txt";

        std::ofstream ofs_cmd(cmd_file);
        ofs_cmd << cmd_str << "\n";

        std::ofstream ofs_cwd(cwd_file);
        ofs_cwd << absPath.string() << "\n";

        std::cout << "[MFuzz][debug] wrote honggfuzz command to "
                  << cmd_file << "\n";
        std::cout << "[MFuzz][debug] working dir: "
                  << absPath << "\n";
    } 
    catch (const std::exception& e) {
        std::cerr << "[MFuzz][debug] failed to export command: "
                << e.what() << "\n";
    }

    // FP_DEBUG gate: do NOT start fuzzer; just wait until honggfuzz shows up
    if (std::getenv("FP_DEBUG") != nullptr) {
        while (true) {
            if (process_exists()) {
                break;
            }
            std::cout << "[FP_DEBUG] waiting for honggfuzz setup....\n";
            std::this_thread::sleep_for(std::chrono::milliseconds(500));
        }
        std::cout << "[FP_DEBUG] honggfuzz has been setup....\n";
        return true;
    } 
    else {
        // Fork+exec to start fuzzer
        pid_t pid = fork();
        if (pid == -1) {
            std::perror("[MFuzz] fork failed");
            return false;
        }

        if (pid == 0) {
            // Child: new process group (like preexec_fn=os.setsid)
            if (setsid() == -1) {
                std::perror("[MFuzz] setsid failed");
            }

            // Build argv for execvp
            std::vector<char*> c_argv;
            c_argv.reserve(args.size() + 1);
            for (auto& s : args) {
                c_argv.push_back(const_cast<char*>(s.c_str()));
            }
            c_argv.push_back(nullptr);

            execvp(c_argv[0], c_argv.data());
            std::perror("[MFuzz] execvp failed");
            std::exit(1);
        } 
        else {
            fuzzer_pid = pid;
            std::cout << "[MFuzz] [session - " << session_id
                    << "] fuzzer started for fuzzing on "
                    << bench_path << "\n";
            const double elapsed = run_schedule_policy(max_time_budget);
            return !child_failed && elapsed >= max_time_budget;
        }
    }

    return false;
}

void MFuzz::request_stop()
{
    stopped.store(true, std::memory_order_relaxed);
    wait_condition.notify_all();
}

bool MFuzz::wait_for_window(unsigned seconds)
{
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(seconds);
    while (!stopped.load(std::memory_order_relaxed)) {
        std::unique_lock<std::mutex> lock(wait_mutex);
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            return true;
        }
        const auto next_check = std::min(deadline, now + std::chrono::seconds(1));
        wait_condition.wait_until(lock, next_check, [this]() {
            return stopped.load(std::memory_order_relaxed);
        });
        lock.unlock();

        if (stopped.load(std::memory_order_relaxed)) {
            return false;
        }
        if (fuzzer_pid > 0) {
            int status = 0;
            const pid_t result = waitpid(fuzzer_pid, &status, WNOHANG);
            if (result == fuzzer_pid) {
                std::cerr << "[MFuzz] honggfuzz exited before the campaign deadline"
                          << " (status=" << status << ")\n";
                fuzzer_pid = -1;
                child_failed = true;
                request_stop();
                return false;
            }
            if (result == -1 && errno != EINTR) {
                std::perror("[MFuzz] waitpid failed");
                fuzzer_pid = -1;
                child_failed = true;
                request_stop();
                return false;
            }
        }
    }
    return false;
}

double MFuzz::run_schedule_policy(double max_time_budget)
{
    if (!scheduler) return 0.0;
    auto drivers = scheduled_drivers.empty() ? scheduler->getAllDrvIds() : scheduled_drivers;
    if (drivers.empty()) return 0.0;

    unsigned window = window_seconds;
    if (window == 0) {
        window = static_cast<unsigned>(max_time_budget / (12.0 * drivers.size()));
        if (window == 0) window = 1;
    }

    size_t index = 0;
    size_t progress_warmup_remaining =
        schedule_policy == "progress" ? drivers.size() : 0;
    double elapsed = 0.0;
    while (!stopped.load(std::memory_order_relaxed) && elapsed < max_time_budget) {
        unsigned slice = static_cast<unsigned>(std::min<double>(window, max_time_budget - elapsed));
        if (slice == 0) break;
        unsigned window_start = static_cast<unsigned>(elapsed);
        if (!wait_for_window(slice)) break;
        elapsed += slice;
        if (stopped.load(std::memory_order_relaxed)) break;

        unsigned current = drivers[index];
        unsigned next = current;
        SyncStats stats;
        std::string phase = "main";

        if (schedule_policy == "progress") {
            /* Synchronize the outgoing driver's contribution first. */
            stats = scheduler->setActiveDriver(current);
            if (progress_warmup_remaining > 0) {
                phase = "warmup";
                progress_warmup_remaining--;
                index = (index + 1) % drivers.size();
                next = drivers[index];
            } else if (stats.newCfgEdges == 0) {
                index = (index + 1) % drivers.size();
                next = drivers[index];
            }
        } else {
            index = (index + 1) % drivers.size();
            if (schedule_policy == "random" && index == 0) {
                std::shuffle(drivers.begin(), drivers.end(), random_engine);
            }
            next = drivers[index];
        }

        if (schedule_policy != "progress" || next != current) {
            double start = UTIL::getCurrentTimeSec();
            SyncStats switched = scheduler->setActiveDriver(next);
            if (schedule_policy != "progress") {
                stats = switched;
            }
            logDriverSwitchCost(UTIL::getCurrentTimeSec() - start);
        }

        logDriverWindow(current, window_start, static_cast<unsigned>(elapsed), stats, phase);
        std::set<unsigned> covered = scheduler->getCoveredFuncs();
        logCoverage(covered);
    }

    stop_fuzzer();
    return elapsed;
}

void MFuzz::stop_fuzzer() 
{
    request_stop();
    if (scheduler) {
        scheduler->dump();
    }

    if (fuzzer_pid > 0) {
        // Send SIGINT and wait
        kill(fuzzer_pid, SIGINT);
        int status = 0;
        waitpid(fuzzer_pid, &status, 0);
        std::cout << "[MFuzz] fuzzer stopped.\n";
        fuzzer_pid = -1;
    }
    
    if (!session_path.empty() && fs::exists(session_path)) {
        std::error_code ec;
        fs::remove_all(session_path, ec);
        if (ec) {
            std::cerr << "[MFuzz] failed to remove session path: "
                        << ec.message() << "\n";
        }
    }
}

double MFuzz::fuzz_one_unit(const std::vector<unsigned>& driver_list, double time_budget)
{
    double escape = 0.0;
    size_t driver_index = 0;

    double switch_interval = time_budget / driver_list.size();
    if (switch_interval < 1.0) {
        switch_interval = 1.0;
    }

    unsigned interval = 0;
    while (!stopped.load(std::memory_order_relaxed) && escape < time_budget) {
        if (!wait_for_window(1)) break;
          
        interval++;
        if (interval < switch_interval) {
            continue;
        }

        interval = 0;
        escape  += switch_interval;

        driver_index = (driver_index + 1) % driver_list.size();
        active_driver = driver_list[driver_index];

        double start_time = UTIL::getCurrentTimeSec();
        scheduler->setActiveDriver(active_driver);
        double drv_switch_cost = UTIL::getCurrentTimeSec() - start_time;
        escape += drv_switch_cost;

        logDriverSwitchCost(drv_switch_cost);
    }

    // log the coverage of this fuzzing unit: timestammp + number of covered funcs
    std::set<unsigned> covered_funcs = scheduler->getCoveredFuncs();
    logCoverage(covered_funcs);

    return escape;
}

double MFuzz::fuzz_by_average(double max_time_budget, unsigned fuzzing_units) 
{
    if (!scheduler) return 0.0;

    auto driver_list = scheduler->getAllDrvIds();
    if (driver_list.empty()) {
        std::cout << "No drivers are loaded!\n";
        stop_fuzzer();
        return 0.0;
    }

    std::cout << "@fuzz_by_average -> drivers: [";
    for (size_t i = 0; i < driver_list.size(); ++i) {
        std::cout << driver_list[i];
        if (i + 1 < driver_list.size()) std::cout << ", ";
    }
    std::cout << "], driver_num:" << driver_list.size()<< "\n";

    double escape = 0.0;
    double time_budget_per_unit = max_time_budget / fuzzing_units;
    for (unsigned unit = 0; unit < fuzzing_units; ++unit) {
        std::cout << "[fuzz_by_average] fuzzing unit " << (unit + 1)
                    << "/" << fuzzing_units << " ...\n";
        
        escape += fuzz_one_unit(driver_list,time_budget_per_unit);
        if (escape >= max_time_budget || stopped.load(std::memory_order_relaxed)) {
            break;
        }
    }

    return escape;
}

void MFuzz::run_schedule_average(double max_time_budget)
{
    if (fuzz_by_average(max_time_budget) == 0.0) {
        return;
    }

    set<unsigned> coved_funcs = scheduler->getCoveredFuncs();
    std::cout << "[run_schedule_average][" << coved_funcs.size()
                << "]coved_funcs -> [";
    for (auto it = coved_funcs.begin(); it != coved_funcs.end(); ++it) {
        std::cout << *it;
        if (std::next(it) != coved_funcs.end()) std::cout << ", ";
    }
    std::cout << "]\n";

    stop_fuzzer();
}
