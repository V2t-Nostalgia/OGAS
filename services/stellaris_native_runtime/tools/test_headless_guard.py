import pytest

from headless_guard import patch_headless_guard


def source():
    return '''
static void my_FrontendDlcViewUpdate(void *view) {
\tif (g_newgame) return ng_menu(g_menu_frames);
}
static void post_tick(void) {
\t((void (*)(void *, int))a_PostCommandToSession)(p, 0);
}
static void view_menu_one(void) {
\tsscanf(C.line, "%63s %959[^\\n]", verb, arg);
}
static void view_command(void *gs) {
\tsscanf(C.line, "%63s %959[^\\n]", verb, arg);
\t\tstep_days(gs, days);
\t\treply_fmt("ok pause");
\t\t\t\t((void (*)(void *))a_LeaveSystem)(cam);
}
static struct symreq g_view_syms[] = {
};
\tif (g_state == ST_DONE) return 0;
if (g_rng_pos_set >= 0) {
if (g_rng_pos_set >= 0) {
\t\twhile (total_ticks(gs) < target) {
\t\twrite_gamestate_and_exit(gs);
\t\twrite_gamestate_and_exit(gs);
\twhile (I32((char *)gs + 0xc4) < target) {
\t\tif (g_autosave) handle_autosave(gs);
\t\tif (g_autosave) handle_autosave(gs);
// Existing disconnect fix must remain untouched.
static void app_update(void) {
    update_engine();
}
static void console_cmd(const char *arg) {
\tchar mangled[160];
    console_engine(arg);
}
static void handle_autosave(void *gs) {
    save_engine(gs);
\tif (g_autosave_dir) move_autosaves();
}
static void save_cmd(void *gs, const char *arg) {
\thandle_autosave(gs);
\treply_fmt("ok save %s", arg);
}
static void start_run(void *gs) {
    *(volatile uint32_t *)a_Random = (uint32_t)g_rng_pos_set;
    *(volatile uint32_t *)a_nRandomCount = (uint32_t)g_rng_pos_set;
}
static void ng_menu(int frame) {
    start_new_game(frame);
}
*(volatile uint32_t *)a_Random = (uint32_t)g_rng_pos_set;
*(volatile uint32_t *)a_nRandomCount = (uint32_t)g_rng_pos_set;
((void (*)(void *, const void *, int, const void *))a_LaunchSave)(fe, path, 0, (char *)fe + 0x250);
((void (*)(void *, const void *, int, const void *))a_LaunchSave)(fe, path, 0, (char *)fe + 0x250);
int ok = ((int (*)(void *))a_SaveGameCheckMakeSave)(path) & 1;
int ok = ((int (*)(void *))a_SaveGameCheckMakeSave)(path) & 1;
'''


def test_standard_guard_has_no_test_command_exemption_and_gates_both_dispatchers():
    result = patch_headless_guard(source())
    assert '"mp_"' not in result
    assert 'if (!(headless_guard_ready())' in result
    assert 'if (!(headless_guard_write_allowed())' in result
    assert 'iag_multiplayer_post_command' in result
    assert 'a_PostCommandToSession)(p, 0)' not in result
    assert 'while (headless_guard_write_allowed() && I32' in result
    assert 'while (headless_guard_write_allowed() && total_ticks' in result
    assert 'multiplayer_guard_step_interrupted' in result
    assert result.count('if (headless_guard_write_allowed() && g_rng_pos_set >= 0)') == 2
    assert 'Existing disconnect fix must remain untouched.' in result
    assert 'headless_guard_execute(console_cmd_invoke, (void*)arg, 0)' in result
    assert 'multiplayer_guard_console_handler_not_qualified' in result
    assert 'multiplayer_guard_external_input_not_qualified' in result
    assert 'iag_headless_set_pause' in result
    assert 'pause post_returned_verify_state' in result
    assert result.index('a_AbortObjectFocus)(cam)') < result.index('a_LeaveSystem)(cam)')
    assert 'headless_guard_execute(view_command_invoke, (void*)gs, 0)' in result
    assert 'headless_guard_execute(ng_menu_invoke, &frame, 1)' in result
    assert 'headless_guard_execute(app_update_invoke, NULL, 0)' in result
    assert 'headless_guard_execute(save_cmd_invoke, &call, 0)' in result
    assert result.count('int ok = headless_writer(path) & 1;') == 2
    body = result.split('static void handle_autosave_engine(void *gs) {')[1].split('\n}')[0]
    assert 'move_autosaves' not in body


def test_lab_only_explicitly_exempts_experiment_verbs():
    result = patch_headless_guard(source(), multiplayer_lab=True)
    assert result.count('strncmp(verb, "mp_", 3)') == 2
    assert result.count('strncmp(verb,"mp_",3)') == 2


def test_save_success_reply_follows_completed_native_save_and_file_move():
    result = patch_headless_guard(source())
    invoke = result.split('static void save_cmd_invoke(void *opaque) {')[1].split('\n}')[0]
    wrapper = result.split('static void save_cmd(void *gs, const char *arg) {')[1].split('\n}')[0]
    assert 'reply_fmt("ok save' not in invoke
    assert invoke.index('handle_autosave_engine(gs)') < invoke.index('call->completed = 1')
    assert 'struct headless_save_call call = {gs, arg, 0};' in wrapper
    assert wrapper.index('headless_guard_execute(') < wrapper.index('admission == 1 && call.completed')
    assert wrapper.index('move_autosaves()') < wrapper.index('reply_fmt("ok save %s", arg)')
    assert 'if (admission != 1) reply_fmt("error multiplayer_guard_save_' in wrapper


def test_save_reply_protocol_drift_is_rejected_before_patching():
    with pytest.raises(ValueError,match='anchor mismatch'):
        patch_headless_guard(source().replace('reply_fmt("ok save %s", arg)', 'reply_fmt("ok queued")'))


def test_unknown_or_already_patched_source_is_rejected():
    with pytest.raises(ValueError, match="anchor mismatch"):
        patch_headless_guard(source().replace('a_PostCommandToSession)(p, 0)', 'unexpected(p, 0)'))
    with pytest.raises(ValueError, match="anchor mismatch"):
        patch_headless_guard(patch_headless_guard(source()))
