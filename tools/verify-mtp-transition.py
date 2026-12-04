#!/usr/bin/env python3
"""Compile actual MTP transitions with delayed init and no connected gadget."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def function(text, signature):
    start = text.index(signature)
    brace = text.index('{', start)
    end, depth = brace + 1, 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


def verify(source):
    text = (source / 'bootable/recovery/partitionmanager.cpp').read_text()
    methods = '\n'.join(function(text, sig) for sig in [
        'static bool sheng_wait_for_usb_disconnect()',
        'bool TWPartitionManager::Enable_MTP(void)',
        'bool TWPartitionManager::Disable_MTP(void)'])
    cpp = r'''
#include <cassert>
#include <cerrno>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#include <sys/types.h>
using namespace std;
#define SHENG_PARTITION_POLICY
#define TW_HAS_MTP
#define PROPERTY_VALUE_MAX 92
#define SIGKILL 9
#define LOGERR(...) ((void)0)
#define LOGINFO(...) ((void)0)
map<string,string> props;
vector<string> requests;
int sleeps, elapsed, closes, storages, fork_result=42, waited=-1, killed=-1;
int wait_interruptions=0, wait_calls=0;
bool disconnect_ack=true;
int property_get(const char* key, char* value, const char* fallback) {
    auto i=props.find(key); strcpy(value, i==props.end()?fallback:i->second.c_str()); return strlen(value);
}
int property_set(const char* key, const char* value) {
    props[key]=value;
    if (string(key)=="sys.usb.config") requests.push_back(value);
    return 0;
}
int usleep(unsigned int usec) {
    elapsed+=usec; ++sleeps;
    // Model init taking two polling iterations to unbind. Active gadget
    // acknowledgement is intentionally absent, as with no cable or OTG.
    if(disconnect_ack && sleeps==2) props["sys.usb.state"]="none";
    return 0;
}
int pipe(int* fds) {fds[0]=10; fds[1]=11; return 0;}
int close(int) {++closes; return 0;}
int kill(int pid, int) {killed=pid; return 0;}
int waitpid(int pid, int*, int) {
 waited=pid; ++wait_calls;
 if (wait_interruptions-- > 0) {errno=EINTR; return -1;}
 return pid;
}
void gui_err(const char*) {}
struct TWFunc {static void write_to_file(const char*, const string&) {}}
;
struct DataManager {
 static int GetIntValue(const char*) {return 0;}
 static void SetValue(const char* k, int v) {props[k]=to_string(v);}
};
struct twrpMtp {explicit twrpMtp(int) {} int forkserver(int*) {return fork_result;}};
struct TWPartitionManager {
 int mtppid=0, mtp_write_fd=-1;
 bool Enable_MTP(void); bool Disable_MTP(void);
 void Add_All_MTP_Storage() {++storages;}
};
'''
    cpp += methods
    cpp += r'''
void reset(const char* mode) {
 props={{"sys.usb.config",mode},{"sys.usb.state",mode}};
 requests.clear(); sleeps=elapsed=closes=storages=0;
 fork_result=42; disconnect_ack=true; waited=killed=-1; wait_interruptions=wait_calls=0;
}
int main() {
 for(const char* role : {"device", "host", "none"}) {
  reset("adb"); props["sys.sheng.usb.role"]=role;
  TWPartitionManager p;
  assert(p.Enable_MTP());
  assert(elapsed==20000 && storages==1 && p.mtppid==42);
  assert(props["sys.usb.config"]=="mtp,adb");
  assert(props["sys.usb.state"]=="none");
  assert(props["tw_mtp_enabled"]=="1");
  assert((requests==vector<string>{"none","mtp,adb"}));
  // Already-enabled calls do not spawn another child or disconnect again.
  assert(p.Enable_MTP()); assert(requests.size()==2 && storages==1);

  reset("mtp,adb"); props["sys.sheng.usb.role"]=role;
  wait_interruptions=1;
  p.mtppid=42; p.mtp_write_fd=11;
  assert(p.Disable_MTP());
  assert(elapsed==22000 && killed==42 && p.mtppid==0);
  assert(waited==42 && wait_calls==2);
  assert(props["sys.usb.config"]=="adb" && props["tw_mtp_enabled"]=="0");
  assert((requests==vector<string>{"none","adb"}));
 }
 reset("mtp,adb"); TWPartitionManager boot;
 assert(boot.Enable_MTP()); assert(elapsed==0 && storages==1);
 reset("adb"); TWPartitionManager failed;
 disconnect_ack=false;
 assert(!failed.Enable_MTP());
 assert(elapsed==1000000 && closes==2 && storages==0 && failed.mtppid==0);
 assert((requests==vector<string>{"none"}));
 reset("mtp,adb"); failed.mtppid=42; disconnect_ack=false;
 assert(!failed.Disable_MTP()); assert(killed==-1 && failed.mtppid==42);
 reset("adb"); TWPartitionManager disabled;
 assert(disabled.Disable_MTP()); assert(waited==-1);
 reset("adb"); fork_result=0;
 TWPartitionManager nochild;
 assert(!nochild.Enable_MTP()); assert(closes==2 && storages==0);
}
'''
    with tempfile.TemporaryDirectory(prefix='sheng-mtp-transition-') as folder:
        root = Path(folder)
        (root / 'test.cpp').write_text(cpp)
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Werror', str(root / 'test.cpp'), '-o', str(root / 'test')], check=True)
        subprocess.run([str(root / 'test')], check=True, timeout=5)
    return {'source': str(source), 'delayed_disconnect_roles': ['device', 'host', 'none'],
            'boot_no_gadget_wait': True, 'disconnect_timeout_aborts': True,
            'fork_failure_closes_pipe': True, 'physical_toggle_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    print(json.dumps(verify(parser.parse_args().source), indent=2))
