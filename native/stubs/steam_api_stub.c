/* Stand-in for libsteam_api.so: Steam is not installed/running here.
 *
 * The engine's very first Steam call is
 *     p = SteamInternal_ContextInit(&init);
 *     if (*p != 0) { (*(void**)*p)->slot2(); }
 * i.e. it only touches the interfaces when the context pointer is non-null.  Returning a
 * pointer to a permanently NULL context makes the engine take its "Steam is unavailable"
 * branch and skip that whole block -- which is exactly what a player without Steam gets.
 *
 * Also exports no C++ runtime symbol (the real library bundles its own libstdc++ and exports
 * __cxa_throw / __gxx_personality_v0 / _ZTIN10__cxxabiv1*, which interpose on the game).
 */
typedef unsigned long long SteamAPICall_t;

static void* g_null_context = 0;

int  SteamAPI_Init(void) { return 0; }
int  SteamAPI_IsSteamRunning(void) { return 0; }
void* SteamAPI_GetHSteamUser(void) { return 0; }
void* SteamAPI_GetHSteamPipe(void) { return 0; }
void SteamAPI_RunCallbacks(void) {}
void SteamAPI_Shutdown(void) {}
void SteamAPI_RegisterCallback(void* cb, int id) { (void)cb; (void)id; }
void SteamAPI_UnregisterCallback(void* cb) { (void)cb; }
void SteamAPI_RegisterCallResult(void* cb, SteamAPICall_t h) { (void)cb; (void)h; }
void SteamAPI_UnregisterCallResult(void* cb, SteamAPICall_t h) { (void)cb; (void)h; }
void* SteamGameServer_GetHSteamUser(void) { return 0; }
void SteamGameServer_RunCallbacks(void) {}
void SteamGameServer_Shutdown(void) {}
void* SteamInternal_ContextInit(void* init) { (void)init; return &g_null_context; }
void* SteamInternal_FindOrCreateUserInterface(void* user, const char* version) { (void)user; (void)version; return 0; }
void* SteamInternal_FindOrCreateGameServerInterface(void* a, const char* version) { (void)a; (void)version; return 0; }
int   SteamInternal_GameServer_Init(unsigned a, unsigned short b, unsigned short c, int d, const char* e)
{ (void)a; (void)b; (void)c; (void)d; (void)e; return 0; }
