"""Build isolated Host/Join fixture on existing Headless, preserving disconnect fix."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from headless_experiment import verify_game_identity
from headless_guard import patch_headless_guard

NAMES = {
 "MENU_VTABLE": "_ZTV20CMultiplayerMenuView",
 "SET_GUI": "_ZN14CFrontEndIdler10SetGuiViewE16EFrontendGuiView",
 "HOST": "_ZN20CMultiplayerMenuView4HostEv",
 "HOST_SAVE": "_ZN20CMultiplayerMenuView12HostSaveGameEv",
 "START_HOST": "_ZN20CMultiplayerMenuView11StartHostedEv",
 "JOIN": "_ZN20CMultiplayerMenuView12DoJoinDirectERK11SNetAddressPKcij",
 "CANCEL": "_ZN20CMultiplayerMenuView13CancelHostingEv",
 "BACK": "_ZN20CMultiplayerMenuView18BackFromConnectionEv",
 "RESET": "_ZN20CMultiplayerMenuView12ResetSessionEv",
 "SESSION": "_Z20AccessCurrentSessionv",
 "SESSION_STATE": "_ZNK8CSession8GetStateEv",
 "SERVER_ID": "_ZNK8CSession11GetServerIDEv",
 "STRING_DTOR": "_ZN7CStringD2Ev",
 "NET_CTOR": "_ZN11SNetAddressC1Ev",
 "NET_DTOR": "_ZN11SNetAddressD2Ev",
 "NET_VALID": "_ZNK11SNetAddress7IsValidEv",
 "NET_PARSE": "NetAddressFromCommandLine",
 "NET_FROM_STRING": "NetAddressFromString",
 "LOBBY": "_ZN14CFrontEndIdler6_StateE",
}

def install_fixture(source, defines, fixture):
    marker = "static int menu_command(const char *verb, char *arg) {"
    game = "static void view_command(void *gs) {"
    parse = '\tsscanf(C.line, "%63s %959[^\\n]", verb, arg);'
    if source.count(marker) != 1 or source.count(game) != 1:
        raise ValueError("Multiplayer fixture dispatcher anchor mismatch")
    source = source.replace(marker, defines + "\n" + fixture + "\n" + marker +
                            "\n\tif (multiplayer_lab_command(verb,arg)) return 1;")
    start = source.index(game)
    end = source.index("\n}", start)
    body = source[start:end]
    if body.count(parse) != 1:
        raise ValueError("Multiplayer fixture in-game parser anchor mismatch")
    body = body.replace(parse, parse + "\n\tif (multiplayer_lab_command(verb,arg)) return;")
    return source[:start] + body + source[end:]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--symbol-map",type=Path)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    verify_game_identity(args.binary, "4.5.4" if args.symbol_map else "4.5.2")
    if args.symbol_map:
        manifest=json.loads(args.symbol_map.read_text())
        assert hashlib.file_digest(args.binary.open("rb"),"sha256").hexdigest()==manifest["sha256"]
        symbols={r["raw"]:r["rva"] for r in manifest["symbols"]}
    else:
        symbols={}
        for line in subprocess.check_output(["nm","--defined-only","--format=posix",str(args.binary)],text=True).splitlines():
            fields=line.split()
            if len(fields)>=3: symbols[fields[0]]=int(fields[2],16)
    args.output.mkdir(parents=True,exist_ok=False)
    text=args.source.read_text()
    fixture=(Path(__file__).with_name("multiplayer_headless.c.inc")).read_text()
    defines="\n".join(f"#define MP_{key} 0x{symbols[name]:x}UL" for key,name in NAMES.items())
    text=install_fixture(text, defines, fixture)
    text=patch_headless_guard(text, multiplayer_lab=True)
    generated=args.output/"headless-multiplayer.c"
    generated.write_text(text)
    for header in args.source.parent.glob("*.h"):
        shutil.copy2(header,args.output/header.name)
    command=["gcc","-O2","-g","-std=gnu11","-shared","-fPIC",str(generated),"-o",str(args.output/"headless-multiplayer.so"),"-ldl","-lpthread","-lm","-lcrypto"]
    if args.symbol_map:
        command.insert(1, '-DOGAS_RECOVERED_SYMBOLS="stellaris_4_5_4_symbols.h"')
    subprocess.run(command,check=True)
    (args.output/"manifest.json").write_text(json.dumps({"source_sha256":hashlib.sha256(args.source.read_bytes()).hexdigest(),
        "fixture_sha256":hashlib.sha256(fixture.encode()).hexdigest(),"symbols":{k:symbols[v] for k,v in NAMES.items()},
        "command":command,"synthetic_state_writes":False},indent=2)+"\n")

if __name__=="__main__": main()
