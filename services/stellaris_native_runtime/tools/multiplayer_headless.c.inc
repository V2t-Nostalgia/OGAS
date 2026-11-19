// Disposable experiment only. Uses real, vtable-checked engine menu objects.
// These commands are not part of the shipping Headless or model tool surface.
static int multiplayer_lab_command(const char *verb, const char *arg) {
    if (strncmp(verb, "mp_", 3)) return 0;
    char *fe = *(char **)a_g_CurrentFrontEndIdler;
    if (!fe) { reply_fmt("error multiplayer fixture requires frontend"); return 1; }
    void **views = *(void ***)(fe + 0x6c0);
    void *menu = NULL; int index = -1, selected = -1, consumed = 0;
    char available[128] = "";
    sscanf(arg,"%d %n",&selected,&consumed);
    for (int i=0; views && i<17; i++) {
        if (views[i] && *(uintptr_t *)views[i] == g_base + MP_MENU_VTABLE + 16) {
            size_t used=strlen(available);
            snprintf(available+used,sizeof(available)-used," %d",i);
            if (i==selected) { menu=views[i]; index=i; }
        }
    }
    if (!strcmp(verb,"mp_list")) { reply_fmt("ok multiplayer views:%s",available); return 1; }
    if (!menu) { reply_fmt("error select a verified multiplayer menu index:%s",available); return 1; }
    if (!strcmp(verb,"mp_show")) {
        ((void(*)(void*,int))(g_base+MP_SET_GUI))(fe,index);
    } else if (!strcmp(verb,"mp_host")) {
        ((void(*)(void*))(g_base+MP_HOST))(menu);
    } else if (!strcmp(verb,"mp_host_save")) {
        ((void(*)(void*))(g_base+MP_HOST_SAVE))(menu);
    } else if (!strcmp(verb,"mp_start_host")) {
        ((void(*)(void*))(g_base+MP_START_HOST))(menu);
    } else if (!strcmp(verb,"mp_cancel")) {
        ((void(*)(void*))(g_base+MP_CANCEL))(menu);
    } else if (!strcmp(verb,"mp_back")) {
        ((void(*)(void*))(g_base+MP_BACK))(menu);
    } else if (!strcmp(verb,"mp_reset")) {
        ((void(*)(void*))(g_base+MP_RESET))(menu);
    } else if (!strcmp(verb,"mp_join") || !strcmp(verb,"mp_join_id")) {
        _Alignas(16) unsigned char address[0x58];
        char password[128] = "";
        ((void(*)(void*))(g_base+MP_NET_CTOR))(address);
        if (!strcmp(verb,"mp_join_id")) {
            ((void(*)(const char*,void*))(g_base+MP_NET_FROM_STRING))(arg+consumed,address);
            // Same local input port as the native DoJoinDirect() UI handler.
            *(unsigned short *)(address+0x24)=0x666;
        } else {
            ((void(*)(const char*,void*,char*,int))(g_base+MP_NET_PARSE))(arg+consumed,address,password,sizeof(password));
        }
        if (!strcmp(verb,"mp_join") && !((_Bool(*)(const void*))(g_base+MP_NET_VALID))(address)) {
            ((void(*)(void*))(g_base+MP_NET_DTOR))(address);
            reply_fmt("error invalid parsed network address"); return 1;
        }
        ((void(*)(void*,const void*,const char*,int,unsigned))(g_base+MP_JOIN))(
            menu,address,password,*(int *)((char*)menu+0x778),*(unsigned *)((char*)menu+0x77c));
        // SNetAddress holds a CString at +0x28. Release via the actual destructor.
        ((void(*)(void*))(g_base+MP_NET_DTOR))(address);
    } else if (strcmp(verb,"mp_status")) {
        reply_fmt("error unknown multiplayer fixture verb"); return 1;
    }
    void *session=((void*(*)(void))(g_base+MP_SESSION))();
    int state=session ? ((int(*)(const void*))(g_base+MP_SESSION_STATE))(session) : -1;
    char server_id[128]="";
    if (session && *(void**)((char*)session+0x60)) {
        // Audited nontrivial CString return uses hidden sret then this.
        _Alignas(16) unsigned char id[0x30];
        ((void(*)(void*,const void*))(g_base+MP_SERVER_ID))(id,session);
        snprintf(server_id,sizeof(server_id),"%s",*(const char**)(id+0x10));
        ((void(*)(void*))(g_base+MP_STRING_DTOR))(id);
    }
    reply_fmt("ok %s menu=%d lobby=%d session_state=%d mode=%d flags=%u server_id=%s",verb,index,
        *(int *)(g_base+MP_LOBBY),state,*(int*)((char*)menu+0x778),*(unsigned*)((char*)menu+0x77c),server_id);
    return 1;
}
