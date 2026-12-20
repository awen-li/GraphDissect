#include <cmath>
#include <fstream>
#include <string>
#include "scheduler.h"
#include "driver.h"

static uint64_t readCfgEdges(const string& benchPath, uint64_t fallback)
{
    std::ifstream input(benchPath + "/driver_runtimes/overview.stat");
    std::string line;
    if (!std::getline(input, line)) return fallback;
    const std::string marker = "edges:";
    const size_t begin = line.find(marker);
    if (begin == std::string::npos) return fallback;
    const size_t value_begin = begin + marker.size();
    const size_t value_end = line.find(',', value_begin);
    try {
        return std::stoull(line.substr(value_begin, value_end - value_begin));
    } catch (const std::exception&) {
        return fallback;
    }
}


SyncStats Scheduler::synchronizeGraphs()
{
    SyncStats stats;
    if (activeDriver == 0 ) {
        return stats;
    }
    
    // 1. sync node hit num to graph
    unsigned newHitNodes = 0;
    unsigned totalHitNodes = 0;
    vector<unsigned> updatedNodes = synchronizeNodes(activeDriver, newHitNodes, totalHitNodes);

    // 2. sync edge hit num to graph
    unsigned newHitEdges = synchronizeEdges(updatedNodes, activeDriver);
    const uint64_t cfgEdges = readCfgEdges(benchPath, lastCfgEdges);
    stats.newNodes = newHitNodes;
    stats.newCallEdges = newHitEdges;
    stats.newCfgEdges = cfgEdges >= lastCfgEdges ? cfgEdges - lastCfgEdges : 0;
    stats.totalNodes = totalHitNodes;
    stats.totalCfgEdges = cfgEdges;
    lastCfgEdges = cfgEdges;

    std::cout << "[Scheduler] Switched to driver " << activeDriver
              << "[" <<totalHitNodes<<" / "<<getGraphSize()<<"]"
              << " (updated " << updatedNodes.size() 
              << " nodes with newly discovered " << newHitNodes
              << " nodes, " << newHitEdges << " call-graph edges, and "
              << stats.newCfgEdges << " CFG edges)\n";
    return stats;
}


set<unsigned> Scheduler::getCoveredFuncs()
{
    set<unsigned> covFuncs;

    CGGraph* wCg = cgmk->getWholeCg();
    for (auto itr = wCg->begin(); itr != wCg->end(); itr++) {
        CGNode* node = itr->second;
        
        node->HitNum = getNodeHitNum(node->GetId());
        if (node->HitNum == 0) {
            continue;
        }

        covFuncs.insert(node->GetId());
    }

    return covFuncs;
}

bool Scheduler::getFAddrIdMap() 
{
    fs::path absBenchPath(benchPath);
    const std::string binaryName = absBenchPath.filename().string();
    std::string cmd =
        "FAddr2Gid --bench " + UTIL::shell_quote(absBenchPath.string()) +
        " --binary " + UTIL::shell_quote(binaryName);
    std::cout<< "[Scheduler] getFAddrIdMap cmd: " << cmd << "\n";

    int status = std::system(cmd.c_str());
    return (status != -1) && WIFEXITED(status) && (WEXITSTATUS(status) == 0);
}

SyncStats Scheduler::setActiveDriver(unsigned driverId, bool init)
{
    string activeDrvPath = sessionPath + "/active_driver.drv";

    if (init == true) {
        driverManger->setActiveDriver(activeDrvPath, driverId);
        activeDriver = driverId;
        return {};
    }

    setCovBlock();

    /* syn graph */
    SyncStats stats = synchronizeGraphs();

    /* switch driver */
    activeDriver = driverId;
    driverManger->setActiveDriver(activeDrvPath, activeDriver);

    setCovNonBlock();

    std::cout << "[Scheduler::setActiveDriver] SUCCESS @[" << driverId << "]\n";
    return stats;
}


vector<unsigned> Scheduler::getAllDrvIds()
{
    return driverManger->getAllDrvIds();
}
