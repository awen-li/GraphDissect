#include <chrono>
#include <atomic>
#include <condition_variable>
#include <csignal>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>
#include <random>
#include <unistd.h> 
#include <sys/types.h>
#include <sys/wait.h>
#include "util.h"
#include "scheduler.h" 

namespace fs = std::filesystem;

class MFuzz 
{
public:
    MFuzz(std::string bench, const std::string& fuzzer,
          std::string schedule = "fixed", std::string queue_policy = "shared",
          unsigned window_seconds = 0, unsigned random_seed = 1)
        : bench_path(bench),
          fuzzer(fuzzer),
          fuzzer_pid(-1),
          active_driver(0),
          stopped(false),
          child_failed(false),
          schedule_policy(std::move(schedule)),
          queue_policy(std::move(queue_policy)),
          window_seconds(window_seconds),
          random_seed(random_seed),
          random_engine(random_seed)
    {
        bench_path = UTIL::abs_path(bench_path);
        std::cout << "[MFuzz] benchmark path: " << bench_path << "\n";
        init_session();

        mfuzz_logfile = bench_path + "/mfuzz_f_coverage.log";
        std::error_code ec;
        fs::remove(mfuzz_logfile, ec);

        mfuzz_drv_switch_logfile = bench_path + "/mfuzz_drv_switch_cost.log";
        fs::remove(mfuzz_drv_switch_logfile, ec);

        const char* run_dir = std::getenv("GRAPHDISSECT_RUN_DIR");
        if (run_dir != nullptr && run_dir[0] != '\0') {
            driver_windows_logfile = (fs::path(run_dir) / "driver_windows.csv").string();
        } else {
            driver_windows_logfile = bench_path + "/driver_windows.csv";
        }
        fs::remove(driver_windows_logfile, ec);
    }

    ~MFuzz() 
    {
        
    }

    bool start_fuzzer(double max_time_budget = 24 * 3600);
    void request_stop();
    void stop_fuzzer();

private:
    double check_fcov(double driver_time_budget);
    double fuzz_one_unit(const std::vector<unsigned>& driver_list, double time_budget);
    double fuzz_by_average(double max_time_budget, unsigned fuzzing_units = 12);
    void run_schedule_average(double max_time_budget);
    double run_schedule_policy(double max_time_budget);

    inline void init_session()
    {
        session_id = std::to_string(static_cast<long long>(getpid()));
        const char* configured_tmp = std::getenv("GRAPHDISSECT_WORK_TMP");
        fs::path temp_root = configured_tmp != nullptr && configured_tmp[0] != '\0'
            ? fs::path(configured_tmp)
            : fs::current_path() / ".work-tmp";
        fs::create_directories(temp_root);
        session_path = temp_root / ("hfuzz_" + session_id);

        if (fs::exists(session_path)) {
            std::error_code ec;
            fs::remove_all(session_path, ec);
        }
        fs::create_directories(session_path);
    }

    inline std::pair<fs::path, fs::path> init_fuzzDirectory() 
    {
        std::string fuzz_path = bench_path + "/fuzz";
        
        fs::path fuzz_dir = fs::absolute(fuzz_path);
        if (!fs::exists(fuzz_dir)) {
            fs::create_directories(fuzz_dir);
        }

        fs::path fuzz_in  = fuzz_dir / "in";
        fs::path fuzz_out = fuzz_dir / "out";

        if (!fs::exists(fuzz_in)) {
            fs::create_directories(fuzz_in);
        }
        if (!fs::exists(fuzz_out)) {
            fs::create_directories(fuzz_out);
        }

        return {fuzz_in, fuzz_out};
    }

private:
    std::string bench_path;

    std::string fuzzer;
    pid_t fuzzer_pid;
    int    active_driver;

    std::unique_ptr<Scheduler> scheduler;
    std::string   session_id;
    fs::path      session_path;

    std::atomic<bool> stopped;
    bool child_failed;
    std::mutex wait_mutex;
    std::condition_variable wait_condition;
    std::string mfuzz_logfile;

    std::string mfuzz_drv_switch_logfile;
    std::string driver_windows_logfile;
    unsigned drv_switch_count = 0;
    unsigned driver_window_count = 0;
    std::string schedule_policy;
    std::string queue_policy;
    unsigned window_seconds = 0;
    unsigned random_seed = 1;
    std::mt19937 random_engine;
    std::vector<unsigned> scheduled_drivers;

    bool wait_for_window(unsigned seconds);

private:
    inline void logCoverage(const std::set<unsigned>& covered_funcs)
    {
        // get current timestamp (seconds since epoch)
        auto now = std::chrono::system_clock::now();
        auto ts  = std::chrono::duration_cast<std::chrono::seconds>(
                    now.time_since_epoch()).count();

        std::ofstream ofs(mfuzz_logfile, std::ios::out | std::ios::app);
        if (!ofs.is_open()) {
            // optional: handle error
            return;
        }

        ofs << ts << "," << covered_funcs.size() << "\n";
    }

    inline void logDriverSwitchCost(double drv_switch_cost)
    {
        drv_switch_count++;
        std::ofstream ofs(mfuzz_drv_switch_logfile, std::ios::out | std::ios::app);
        if (!ofs.is_open()) {
            // optional: handle error
            return;
        }

        ofs << drv_switch_count << ":" << drv_switch_cost << "\n";
    }

    inline void logDriverWindow(unsigned driver_id, unsigned start_seconds,
                                unsigned end_seconds, const SyncStats& stats,
                                const std::string& phase)
    {
        const bool new_file = !fs::exists(driver_windows_logfile);
        std::ofstream ofs(driver_windows_logfile, std::ios::out | std::ios::app);
        if (!ofs.is_open()) {
            return;
        }
        if (new_file) {
            ofs << "window,driver_id,start_seconds,end_seconds,allocation_seconds,"
                   "new_cg_nodes,new_callgraph_edges,new_cfg_edges,total_cg_nodes,"
                   "total_cfg_edges,policy,phase\n";
        }
        driver_window_count++;
        ofs << driver_window_count << "," << driver_id << "," << start_seconds
            << "," << end_seconds << "," << (end_seconds - start_seconds)
            << "," << stats.newNodes << "," << stats.newCallEdges << ","
            << stats.newCfgEdges << "," << stats.totalNodes << ","
            << stats.totalCfgEdges << "," << schedule_policy << "," << phase << "\n";
    }
};
