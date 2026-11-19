"""Fail-closed OGAS admission for the pinned Headless, without lab commands."""


def patch_headless_guard(source, *, multiplayer_lab=False):
    def replace(old, new, count=1):
        nonlocal source
        if source.count(old) != count:
            raise ValueError(f"Headless guard anchor mismatch: {old[:80]!r}")
        source = source.replace(old, new)

    marker = "static void my_FrontendDlcViewUpdate(void *view) {"
    replace(marker, '''static int headless_guard_ready(void) {
    _Bool (*locked)(void) = dlsym(RTLD_DEFAULT, "iag_multiplayer_is_locked");
    return locked && dlsym(RTLD_DEFAULT, "iag_multiplayer_write_allowed") &&
        dlsym(RTLD_DEFAULT, "iag_multiplayer_post_command") &&
        dlsym(RTLD_DEFAULT, "iag_multiplayer_execute_guarded") && !locked();
}
static int headless_guard_write_allowed(void) {
    _Bool (*allowed)(void) = dlsym(RTLD_DEFAULT, "iag_multiplayer_write_allowed");
    return headless_guard_ready() && allowed && allowed();
}
static int headless_guard_execute(void (*call)(void*), void *context, unsigned mode) {
    int (*execute)(void (*)(void*), void*, unsigned) =
        dlsym(RTLD_DEFAULT, "iag_multiplayer_execute_guarded");
    return execute ? execute(call, context, mode) : 0;
}
struct headless_writer_call { void *path; int result; };
static void headless_writer_invoke(void *opaque) {
    struct headless_writer_call *call = opaque;
    call->result = ((int (*)(void *))a_SaveGameCheckMakeSave)(call->path);
}
static int headless_writer(void *path) {
    struct headless_writer_call call = {path, 0};
    return headless_guard_execute(headless_writer_invoke, &call, 1) == 1 ? call.result : 0;
}
struct headless_launch_call { void *front; const void *path; };
static void headless_launch_invoke(void *opaque) {
    struct headless_launch_call *call = opaque;
    ((void (*)(void *, const void *, int, const void *))a_LaunchSave)(
        call->front, call->path, 0, (char *)call->front + 0x250);
}
static void headless_launch(void *front, const void *path) {
    struct headless_launch_call call = {front, path};
    (void)headless_guard_execute(headless_launch_invoke, &call, 1);
}
static void headless_rng_invoke(void *opaque) {
    uint32_t value = *(uint32_t*)opaque;
    *(volatile uint32_t *)a_Random = value;
    *(volatile uint32_t *)a_nRandomCount = value;
}
static void headless_set_rng(uint32_t value) {
    (void)headless_guard_execute(headless_rng_invoke, &value, 0);
}
''' + marker)
    replace('\tif (g_newgame) return ng_menu(g_menu_frames);', '''
    if (!headless_guard_ready()) {
        if (g_viewmode) view_menu();
        return;
    }
\tif (g_newgame) return ng_menu(g_menu_frames);''')
    replace('\t((void (*)(void *, int))a_PostCommandToSession)(p, 0);', '''
    _Bool (*post)(void*) = dlsym(RTLD_DEFAULT, "iag_multiplayer_post_command");
    if (!post || !post(p)) {
        ((void(*)(void*))(*(void***)p)[1])(p);
        return;
    }''')
    parse = '\tsscanf(C.line, "%63s %959[^\\n]", verb, arg);'
    if source.count(parse) != 2:
        raise ValueError("Headless guard expects exactly two command dispatchers")
    for name, permit in (("view_menu_one", "headless_guard_ready()"),
                         ("view_command", "headless_guard_write_allowed()")):
        signature = f"static void {name}(" + ("void" if name == "view_menu_one" else "void *gs") + ") {"
        start = source.index(signature)
        index = source.index(parse, start) + len(parse)
        lab = ' && strncmp(verb, "mp_", 3)' if multiplayer_lab else ""
        source = source[:index] + f'''
    if (!({permit}){lab} && strcmp(verb,"state") && strcmp(verb,"frame") &&
        strcmp(verb,"quit") && strcmp(verb,"view")) {{
        reply_fmt("error multiplayer_guard_write_denied"); return;
    }}
''' + source[index:]
    replace('\tif (g_state == ST_DONE) return 0;',
            '\tif (!headless_guard_write_allowed() || g_state == ST_DONE) return 0;')
    replace('if (g_rng_pos_set >= 0) {',
            'if (headless_guard_write_allowed() && g_rng_pos_set >= 0) {', count=2)
    replace('\t\twhile (total_ticks(gs) < target) {',
            '\t\twhile (headless_guard_write_allowed() && total_ticks(gs) < target) {')
    replace('\t\twrite_gamestate_and_exit(gs);',
            '\t\tif (headless_guard_write_allowed()) write_gamestate_and_exit(gs);', count=2)
    replace('\twhile (I32((char *)gs + 0xc4) < target) {',
            '\twhile (headless_guard_write_allowed() && I32((char *)gs + 0xc4) < target) {')
    replace('\t\tif (g_autosave) handle_autosave(gs);',
            '\t\tif (headless_guard_write_allowed() && g_autosave) handle_autosave(gs);', count=2)
    replace('\t\tstep_days(gs, days);', '''\t\tstep_days(gs, days);
        if (!headless_guard_write_allowed()) {
            reply_fmt("error multiplayer_guard_step_interrupted"); return;
        }''')
    # Each wrapper covers one synchronous entry, never the enclosing Step loop,
    # controller socket, frame wait, or the filesystem move after a save.
    def scope_function(name, declaration, argument, mode=0, after="", body_transform=None, before=""):
        nonlocal source
        signature = f"static void {name}({declaration}) {{"
        if source.count(signature) != 1:
            raise ValueError(f"Headless scoped function mismatch: {name}")
        start = source.index(signature)
        end = source.index("\n}", start) + 2  # Pinned C uses column-zero function braces.
        body = source[start:end].replace(signature, f"static void {name}_engine({declaration}) {{", 1)
        if body_transform:
            body = body_transform(body)
        context = "unused" if declaration == "void" else "context"
        call = "" if declaration == "void" else "context"
        wrapper = body + f'''
static void {name}_invoke(void *{context}) {{
    {"(void)unused;" if declaration == "void" else ""}
    {name}_engine({call});
}}
static void {name}({declaration}) {{
    {before}
    int admission = headless_guard_execute({name}_invoke, {"NULL" if declaration == "void" else "(void*)" + argument}, {mode});
    {after}
}}
'''
        source = source[:start] + wrapper + source[end:]

    scope_function("app_update", "void", "", after="(void)admission;")
    scope_function("console_cmd", "const char *arg", "arg",
                   after='if (admission != 1) reply_fmt("error multiplayer_guard_console_%s", admission ? "outcome_unknown" : "denied");')
    # Do not put arbitrary dynamically resolved console handlers (including
    # networking/connection commands) under the transition mutex.
    replace('\tchar mangled[160];', '''
    if (strcmp(name,"Play") && strcmp(name,"Minerals") && strcmp(name,"Effect") &&
        strcmp(name,"Event") && strcmp(name,"Observe")) {
        reply_fmt("error multiplayer_guard_console_handler_not_qualified"); return;
    }
\tchar mangled[160];''')
    replace('\t\treply_fmt("ok pause");', '''
        int (*set_pause)(_Bool) = dlsym(RTLD_DEFAULT, "iag_headless_set_pause");
        if (strcmp(arg,"on") && strcmp(arg,"off")) {
            reply_fmt("error pause: on or off required"); return;
        }
        int outcome = set_pause ? set_pause(!strcmp(arg,"on")) : 0;
        reply_fmt(outcome == 1 ? "ok pause post_returned_verify_state" :
            outcome == 2 ? "error pause outcome_unknown" : "error pause denied");''')
    replace('static struct symreq g_view_syms[] = {', '''static uintptr_t a_AbortObjectFocus;
static struct symreq g_view_syms[] = {
    {"_ZN11CGameCamera16AbortObjectFocusEv", &a_AbortObjectFocus},''')
    replace('\t\t\t\t((void (*)(void *))a_LeaveSystem)(cam);', '''
                ((void (*)(void *))a_AbortObjectFocus)(cam);
\t\t\t\t((void (*)(void *))a_LeaveSystem)(cam);''')
    move = '\tif (g_autosave_dir) move_autosaves();'
    if source.count(move) != 1:
        raise ValueError("Headless autosave move anchor mismatch")
    scope_function("handle_autosave", "void *gs", "gs",
                   after='if (admission == 1 && g_autosave_dir) move_autosaves();',
                   body_transform=lambda body: body.replace(move, ""))
    # save_cmd has two arguments; use a fixed local context rather than a lease
    # token that could be leaked or released from a different thread.
    signature = 'static void save_cmd(void *gs, const char *arg) {'
    replace(signature, '''struct headless_save_call { void *gs; const char *arg; int completed; };
static void save_cmd_invoke(void *opaque) {
    struct headless_save_call *call = opaque;
    void *gs = call->gs; const char *arg = call->arg;''')
    replace('\thandle_autosave(gs);', '\thandle_autosave_engine(gs);')
    replace('\treply_fmt("ok save %s", arg);', '\tcall->completed = 1;')
    start = source.index('static void save_cmd_invoke(void *opaque) {')
    end = source.index('\n}', start) + 2
    source = source[:end] + '''
static void save_cmd(void *gs, const char *arg) {
    struct headless_save_call call = {gs, arg, 0};
    int admission = headless_guard_execute(save_cmd_invoke, &call, 0);
    if (admission == 1 && call.completed) {
        if (g_autosave_dir) move_autosaves();
        reply_fmt("ok save %s", arg);
    }
    if (admission != 1) reply_fmt("error multiplayer_guard_save_%s", admission ? "outcome_unknown" : "denied");
}
''' + source[end:]
    # Skip the helper definition itself; both original writer call sites change.
    replace('int ok = ((int (*)(void *))a_SaveGameCheckMakeSave)(path) & 1;',
            'int ok = headless_writer(path) & 1;', count=2)
    replace('((void (*)(void *, const void *, int, const void *))a_LaunchSave)(fe, path, 0, (char *)fe + 0x250);',
            'headless_launch(fe, path);', count=2)
    replace('*(volatile uint32_t *)a_Random = (uint32_t)g_rng_pos_set;',
            'headless_set_rng((uint32_t)g_rng_pos_set);', count=2)
    replace('*(volatile uint32_t *)a_nRandomCount = (uint32_t)g_rng_pos_set;', '', count=2)
    scope_function("start_run", "void *gs", "gs", after="(void)admission;")
    # RNG setup inside start_run already owns the scope; use its local callback.
    start = source.index('static void start_run_engine(void *gs) {')
    end = source.index('\n}', start)
    body = source[start:end].replace('headless_set_rng((uint32_t)g_rng_pos_set);',
        'uint32_t rng_value = (uint32_t)g_rng_pos_set; headless_rng_invoke(&rng_value);')
    source = source[:start] + body + source[end:]
    # XTest is an external asynchronous input queue, not a synchronous native
    # mutation. It cannot be serialized by holding this mutex across XSync.
    for name, declaration, argument, mode in (("view_menu_one", "void", "", 1),
                                              ("view_command", "void *gs", "gs", 0)):
        bypass = ('!strcmp(verb,"state") || !strcmp(verb,"frame") || !strcmp(verb,"quit") || '
                  '!strcmp(verb,"load")')
        if mode == 0:
            bypass += ' || !strcmp(verb,"step") || !strcmp(verb,"console") || !strcmp(verb,"save") || !strcmp(verb,"pause")'
        if multiplayer_lab:
            bypass += ' || !strncmp(verb,"mp_",3)'
        before = f'''
    char verb[64] = ""; sscanf(C.line, "%63s", verb);
    if (!strcmp(verb,"key") || !strcmp(verb,"hold") || !strcmp(verb,"mouse") ||
        !strcmp(verb,"move") || !strcmp(verb,"button") || !strcmp(verb,"click") ||
        !strcmp(verb,"wheel") || !strcmp(verb,"scroll") || !strcmp(verb,"drag")) {{
        reply_fmt("error multiplayer_guard_external_input_not_qualified"); return;
    }}
    if ({bypass}) {{ {name}_engine({argument}); return; }}
'''
        scope_function(name, declaration, argument, mode,
            before=before, after='if (admission != 1) reply_fmt("error multiplayer_guard_dispatch_%s", admission ? "outcome_unknown" : "denied");')
    signature = 'static void ng_menu(int frame) {'
    replace(signature, 'static void ng_menu_engine(int frame) {')
    start = source.index('static void ng_menu_engine(int frame) {')
    end = source.index('\n}', start) + 2
    source = source[:end] + '''
static void ng_menu_invoke(void *opaque) { ng_menu_engine(*(int*)opaque); }
static void ng_menu(int frame) {
    (void)headless_guard_execute(ng_menu_invoke, &frame, 1);
}
''' + source[end:]
    return source
