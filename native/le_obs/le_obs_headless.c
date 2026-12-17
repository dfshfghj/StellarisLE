/* le_obs_headless.c -- headless hooks: GL/X11/SDL stubs, GLEW pointer filling, asset blocking. */
#include "le_obs_internal.h"

volatile unsigned long g_blocked;
char g_block[12][16];
int g_block_n;
char g_bdirs[8][64];
int g_bdir_n;
unsigned long g_tex_skipped;
volatile int g_no_tex;

/* ---- GL texture upload suppression (headless) ---------------------------
 * LE_NO_TEX=1: texture uploads are what makes startup crawl in WSL (thousands of interface
 * DDS -> gallium -> d3d12 D3DKMT calls). Rendering is trimmed anyway, so upload a 1x1 texel
 * for glTexImage2D and no-op sub-image/compressed uploads fetched via glXGetProcAddressARB. */
typedef void (*gltex2_fn)(unsigned int, int, int, int, int, int, unsigned int, unsigned int, const void*);
typedef void (*glvoid_fn)(void);

__attribute__((visibility("default")))
void glTexImage2D(unsigned int target, int level, int internalformat, int width, int height,
                  int border, unsigned int format, unsigned int type, const void* pixels) {
    if (g_no_tex) { g_tex_skipped++; (void)target; (void)level; (void)internalformat; (void)width;
                    (void)height; (void)border; (void)format; (void)type; (void)pixels; return; }
    static gltex2_fn real;
    if (!real) real = (gltex2_fn)dlsym(RTLD_NEXT, "glTexImage2D");
    if (real) real(target, level, internalformat, width, height, border, format, type, pixels);
}

__attribute__((visibility("default")))
void glDeleteTextures(int n, const unsigned int* ids) {
    if (g_no_tex) { g_tex_skipped++; (void)n; (void)ids; return; }
    typedef void (*fn_t)(int, const unsigned int*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glDeleteTextures");
    if (real) real(n, ids);
}

__attribute__((visibility("default")))
void glTexParameteri(unsigned int target, unsigned int pname, int param) {
    if (g_no_tex) { (void)target; (void)pname; (void)param; return; }
    typedef void (*fn_t)(unsigned int, unsigned int, int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glTexParameteri");
    if (real) real(target, pname, param);
}

__attribute__((visibility("default")))
void glTexParameterf(unsigned int target, unsigned int pname, float param) {
    if (g_no_tex) { (void)target; (void)pname; (void)param; return; }
    typedef void (*fn_t)(unsigned int, unsigned int, float);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glTexParameterf");
    if (real) real(target, pname, param);
}

__attribute__((visibility("default")))
void glTexSubImage2D(unsigned int target, int level, int x, int y, int w, int h,
                     unsigned int format, unsigned int type, const void* pixels) {
    if (g_no_tex) { g_tex_skipped++; return; }
    typedef void (*fn_t)(unsigned int, int, int, int, int, int, unsigned int, unsigned int, const void*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glTexSubImage2D");
    if (real) real(target, level, x, y, w, h, format, type, pixels);
}

__attribute__((visibility("default")))
void glCopyTexSubImage2D(unsigned int target, int level, int x, int y, int x2, int y2, int w, int h) {
    if (g_no_tex) { g_tex_skipped++; return; }
    typedef void (*fn_t)(unsigned int, int, int, int, int, int, int, int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glCopyTexSubImage2D");
    if (real) real(target, level, x, y, x2, y2, w, h);
}

static void gl_noop(void) {}

__attribute__((visibility("default")))
void glGenTextures(int n, unsigned int* ids) {
    if (g_no_tex) { g_tex_skipped++; for (int i = 0; i < n; i++) ids[i] = 1u; return; }
    typedef void (*fn_t)(int, unsigned int*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGenTextures");
    if (real) real(n, ids);
}

__attribute__((visibility("default")))
void glBindTexture(unsigned int target, unsigned int id) {
    if (g_no_tex) { (void)target; (void)id; return; }
    typedef void (*fn_t)(unsigned int, unsigned int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glBindTexture");
    if (real) real(target, id);
}

__attribute__((visibility("default")))
void glGenBuffers(int n, unsigned int* ids) {
    if (g_no_tex) { g_tex_skipped++; for (int i = 0; i < n; i++) ids[i] = 1u; return; }
    typedef void (*fn_t)(int, unsigned int*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGenBuffers");
    if (real) real(n, ids);
}

__attribute__((visibility("default")))
void glBindBuffer(unsigned int target, unsigned int id) {
    if (g_no_tex) { (void)target; (void)id; return; }
    typedef void (*fn_t)(unsigned int, unsigned int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glBindBuffer");
    if (real) real(target, id);
}

__attribute__((visibility("default")))
void glBufferData(unsigned int target, long size, const void* data, unsigned int usage) {
    if (g_no_tex) { g_tex_skipped++; return; }
    typedef void (*fn_t)(unsigned int, long, const void*, unsigned int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glBufferData");
    if (real) real(target, size, data, usage);
}

__attribute__((visibility("default")))
void glBufferSubData(unsigned int target, long off, long size, const void* data) {
    if (g_no_tex) { g_tex_skipped++; return; }
    typedef void (*fn_t)(unsigned int, long, long, const void*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glBufferSubData");
    if (real) real(target, off, size, data);
}

/* ---- complete headless: no-GL symbol stubs ------------------------------
 * LE_NO_GL=1: there is no X display and no GL context. The engine's GL backend still
 * runs its normal init/state bookkeeping, so every directly imported GL/GLX entry
 * point is answered locally with deterministic values; GLEW pointers are filled in
 * gl_fill_glew_ptrs() below. No call reaches libGL/libGLX. */
static uintptr_t gl_generic_stub(void) { return 0; }

__attribute__((visibility("default")))
const unsigned char* glGetString(unsigned int name) {
    if (g_no_gl) {
        switch (name) {
            case 0x1F02u: /* GL_VERSION */ return (const unsigned char*)"4.5 (Compatibility Profile) Mesa 25.2.8-0ubuntu0.24.04.5";
            case 0x1F03u: /* GL_EXTENSIONS */ return (const unsigned char*)"";
            case 0x1F00u: return (const unsigned char*)"Mesa";
            case 0x1F01u: return (const unsigned char*)"llvmpipe";
            case 0x8B8Cu: return (const unsigned char*)"4.50";
            default: return (const unsigned char*)"";
        }
    }
    typedef const unsigned char* (*fn_t)(unsigned int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGetString");
    return real ? real(name) : NULL;
}

__attribute__((visibility("default")))
void glGetIntegerv(unsigned int pname, int* data) {
    if (g_no_gl) {
        if (!data) return;
        switch (pname) {
            case 0x0D33u: data[0] = 16384; break;            /* GL_MAX_TEXTURE_SIZE */
            case 0x0D3Au: data[0] = 16384; data[1] = 16384; break; /* GL_MAX_VIEWPORT_DIMS */
            case 0x0BA2u: data[0] = 0; data[1] = 0; data[2] = 1280; data[3] = 720; break; /* GL_VIEWPORT */
            case 0x0C10u: data[0] = 0; data[1] = 0; data[2] = 1280; data[3] = 720; break; /* GL_SCISSOR_BOX */
            case 0x0B40u: data[0] = 16; break; /* GL_MAX_TEXTURE_UNITS / clip planes family */
            case 0x8872u: data[0] = 16; break; /* GL_MAX_TEXTURE_IMAGE_UNITS */
            case 0x8B4Cu: data[0] = 32; break; /* GL_MAX_COMBINED_TEXTURE_IMAGE_UNITS */
            case 0x8B4Du: data[0] = 16; break; /* GL_MAX_VERTEX_TEXTURE_IMAGE_UNITS */
            case 0x8869u: data[0] = 16; break; /* GL_MAX_VERTEX_ATTRIBS */
            case 0x8DFBu: data[0] = 8; break;  /* GL_MAX_DRAW_BUFFERS */
            case 0x8B4Au: data[0] = 8; break;  /* GL_MAX_COLOR_ATTACHMENTS */
            case 0x8D57u: data[0] = 4; break;  /* GL_MAX_SAMPLES */
            case 0x0B74u: data[0] = 0x0203; break; /* GL_DEPTH_FUNC = GL_LESS */
            case 0x0B41u: data[0] = 0; break;
            default: data[0] = 0; break;
        }
        return;
    }
    typedef void (*fn_t)(unsigned int, int*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGetIntegerv");
    if (real) real(pname, data);
}

__attribute__((visibility("default")))
void glGetBooleanv(unsigned int pname, unsigned char* data) {
    if (g_no_gl) {
        if (!data) return;
        switch (pname) {
            case 0x0B72u: data[0] = 1; break; /* GL_DEPTH_WRITEMASK */
            case 0x0C23u: data[0] = 1; data[1] = 1; data[2] = 1; data[3] = 1; break; /* GL_COLOR_WRITEMASK */
            default: data[0] = 0; break;
        }
        return;
    }
    typedef void (*fn_t)(unsigned int, unsigned char*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGetBooleanv");
    if (real) real(pname, data);
}

__attribute__((visibility("default")))
void glGetFloatv(unsigned int pname, float* data) {
    if (g_no_gl) {
        if (!data) return;
        switch (pname) {
            case 0x0C22u: data[0] = 0.0f; data[1] = 0.0f; data[2] = 0.0f; data[3] = 0.0f; break; /* GL_COLOR_CLEAR_VALUE */
            case 0x0B73u: data[0] = 1.0f; break; /* GL_DEPTH_CLEAR_VALUE */
            case 0x0BA2u: data[0] = 0.0f; data[1] = 0.0f; data[2] = 1280.0f; data[3] = 720.0f; break;
            case 0x0C10u: data[0] = 0.0f; data[1] = 0.0f; data[2] = 1280.0f; data[3] = 720.0f; break;
            case 0x0B53u: data[0] = 0.0f; data[1] = 1.0f; break; /* GL_DEPTH_RANGE */
            default: data[0] = 0.0f; break;
        }
        return;
    }
    typedef void (*fn_t)(unsigned int, float*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGetFloatv");
    if (real) real(pname, data);
}

__attribute__((visibility("default")))
unsigned int glGetError(void) {
    if (g_no_gl) return 0;
    typedef unsigned int (*fn_t)(void);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glGetError");
    return real ? real() : 0;
}

#define DEF_GL_VOID(name, sig, call) \
    __attribute__((visibility("default"))) void name sig { \
        if (g_no_gl) return; \
        typedef void (*fn_t) sig; \
        static fn_t real; \
        if (!real) real = (fn_t)dlsym(RTLD_NEXT, #name); \
        if (real) real call; \
    }

DEF_GL_VOID(glAlphaFunc, (unsigned int f, float r), (f, r))
DEF_GL_VOID(glBegin, (unsigned int m), (m))
DEF_GL_VOID(glBlendFunc, (unsigned int s, unsigned int d), (s, d))
DEF_GL_VOID(glClear, (unsigned int m), (m))
DEF_GL_VOID(glClearColor, (float r, float g, float b, float a), (r, g, b, a))
DEF_GL_VOID(glColor4f, (float r, float g, float b, float a), (r, g, b, a))
DEF_GL_VOID(glColorMask, (unsigned char r, unsigned char g, unsigned char b, unsigned char a), (r, g, b, a))
DEF_GL_VOID(glCullFace, (unsigned int m), (m))
DEF_GL_VOID(glDepthFunc, (unsigned int f), (f))
DEF_GL_VOID(glDepthMask, (unsigned char f), (f))
DEF_GL_VOID(glDisable, (unsigned int c), (c))
DEF_GL_VOID(glDrawArrays, (unsigned int m, int first, int count), (m, first, count))
DEF_GL_VOID(glDrawElements, (unsigned int m, int count, unsigned int t, const void* idx), (m, count, t, idx))
DEF_GL_VOID(glEnable, (unsigned int c), (c))
DEF_GL_VOID(glEnd, (void), ())
DEF_GL_VOID(glFrontFace, (unsigned int m), (m))
DEF_GL_VOID(glGetTexImage, (unsigned int t, int l, unsigned int f, unsigned int ty, void* p), (t, l, f, ty, p))
DEF_GL_VOID(glLineWidth, (float w), (w))
DEF_GL_VOID(glLoadIdentity, (void), ())
DEF_GL_VOID(glMatrixMode, (unsigned int m), (m))
DEF_GL_VOID(glOrtho, (double l, double r, double b, double t, double n, double f), (l, r, b, t, n, f))
DEF_GL_VOID(glPixelStorei, (unsigned int p, int v), (p, v))
DEF_GL_VOID(glPolygonMode, (unsigned int f, unsigned int m), (f, m))
DEF_GL_VOID(glReadPixels, (int x, int y, int w, int h, unsigned int f, unsigned int t, void* p), (x, y, w, h, f, t, p))
DEF_GL_VOID(glScissor, (int x, int y, int w, int h), (x, y, w, h))
DEF_GL_VOID(glStencilFunc, (unsigned int f, int r, unsigned int m), (f, r, m))
DEF_GL_VOID(glStencilMask, (unsigned int m), (m))
DEF_GL_VOID(glStencilOp, (unsigned int a, unsigned int b, unsigned int c), (a, b, c))
DEF_GL_VOID(glTexEnvf, (unsigned int t, unsigned int p, float v), (t, p, v))
DEF_GL_VOID(glVertex2f, (float x, float y), (x, y))
DEF_GL_VOID(glViewport, (int x, int y, int w, int h), (x, y, w, h))

__attribute__((visibility("default")))
const char* glXGetClientString(void* dpy, int name) {
    if (g_no_gl) { (void)dpy; (void)name; return "headless"; }
    typedef const char* (*fn_t)(void*, int);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glXGetClientString");
    return real ? real(dpy, name) : "";
}

__attribute__((visibility("default")))
int glXQueryVersion(void* dpy, int* major, int* minor) {
    if (g_no_gl) {
        (void)dpy;
        if (major) *major = 1;
        if (minor) *minor = 4;
        return 1;
    }
    typedef int (*fn_t)(void*, int*, int*);
    static fn_t real;
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glXQueryVersion");
    return real ? real(dpy, major, minor) : 0;
}

__attribute__((visibility("default")))
void* glXGetProcAddressARB(const unsigned char* name) {
    typedef void* (*fn_t)(const unsigned char*);
    static fn_t real;
    if (g_no_gl && name) {
        const char* n = (const char*)name;
        if (!strcmp(n, "glGetString")) return (void*)glGetString;
        if (!strcmp(n, "glGetIntegerv")) return (void*)glGetIntegerv;
        if (!strcmp(n, "glGetBooleanv")) return (void*)glGetBooleanv;
        if (!strcmp(n, "glGetFloatv")) return (void*)glGetFloatv;
        if (!strcmp(n, "glGetError")) return (void*)glGetError;
        if (!strcmp(n, "glGenTextures")) return (void*)glGenTextures;
        if (!strcmp(n, "glBindTexture")) return (void*)glBindTexture;
        if (!strcmp(n, "glDeleteTextures")) return (void*)glDeleteTextures;
        if (!strcmp(n, "glTexImage2D")) return (void*)glTexImage2D;
        if (!strcmp(n, "glTexSubImage2D")) return (void*)glTexSubImage2D;
        if (!strcmp(n, "glCopyTexSubImage2D")) return (void*)glCopyTexSubImage2D;
        if (!strcmp(n, "glTexParameteri")) return (void*)glTexParameteri;
        if (!strcmp(n, "glTexParameterf")) return (void*)glTexParameterf;
        if (!strcmp(n, "glGenBuffers")) return (void*)glGenBuffers;
        if (!strcmp(n, "glBindBuffer")) return (void*)glBindBuffer;
        if (!strcmp(n, "glBufferData")) return (void*)glBufferData;
        if (!strcmp(n, "glBufferSubData")) return (void*)glBufferSubData;
        if (!strcmp(n, "glGetTexImage")) return (void*)glGetTexImage;
        if (!strcmp(n, "glReadPixels")) return (void*)glReadPixels;
        if (!strcmp(n, "glViewport")) return (void*)glViewport;
        if (!strcmp(n, "glClear")) return (void*)glClear;
        if (!strcmp(n, "glClearColor")) return (void*)glClearColor;
        if (!strcmp(n, "glEnable")) return (void*)glEnable;
        if (!strcmp(n, "glDisable")) return (void*)glDisable;
        if (!strcmp(n, "glBlendFunc")) return (void*)glBlendFunc;
        if (!strcmp(n, "glColorMask")) return (void*)glColorMask;
        if (!strcmp(n, "glDepthMask")) return (void*)glDepthMask;
        if (!strcmp(n, "glDepthFunc")) return (void*)glDepthFunc;
        if (!strcmp(n, "glScissor")) return (void*)glScissor;
        if (!strcmp(n, "glStencilFunc")) return (void*)glStencilFunc;
        if (!strcmp(n, "glStencilMask")) return (void*)glStencilMask;
        if (!strcmp(n, "glStencilOp")) return (void*)glStencilOp;
        if (!strcmp(n, "glCullFace")) return (void*)glCullFace;
        if (!strcmp(n, "glFrontFace")) return (void*)glFrontFace;
        if (!strcmp(n, "glPolygonMode")) return (void*)glPolygonMode;
        if (!strcmp(n, "glLineWidth")) return (void*)glLineWidth;
        if (!strcmp(n, "glPixelStorei")) return (void*)glPixelStorei;
        if (!strcmp(n, "glMatrixMode")) return (void*)glMatrixMode;
        if (!strcmp(n, "glLoadIdentity")) return (void*)glLoadIdentity;
        if (!strcmp(n, "glOrtho")) return (void*)glOrtho;
        if (!strcmp(n, "glBegin")) return (void*)glBegin;
        if (!strcmp(n, "glEnd")) return (void*)glEnd;
        if (!strcmp(n, "glVertex2f")) return (void*)glVertex2f;
        if (!strcmp(n, "glColor4f")) return (void*)glColor4f;
        if (!strcmp(n, "glDrawArrays")) return (void*)glDrawArrays;
        if (!strcmp(n, "glDrawElements")) return (void*)glDrawElements;
        if (!strcmp(n, "glTexEnvf")) return (void*)glTexEnvf;
        if (!strcmp(n, "glAlphaFunc")) return (void*)glAlphaFunc;
        return (void*)gl_generic_stub;
    }
    if (!real) real = (fn_t)dlsym(RTLD_NEXT, "glXGetProcAddressARB");
    if (g_no_tex && name) {
        const char* n = (const char*)name;
        static const char* skip[] = {
            "glCompressedTexImage2D", "glCompressedTexSubImage2D",
            "glCompressedTexImage3D", "glCompressedTexSubImage3D",
            "glTexImage2D", "glTexSubImage2D", "glTexImage3D", "glTexSubImage3D",
            "glCopyTexSubImage2D", "glGenerateMipmap", "glTexStorage2D", "glTexStorage3D",
            "glDeleteTextures", "glTexParameteri", "glTexParameterf",
            NULL
        };
        for (int i = 0; skip[i]; i++)
            if (!strcmp(n, skip[i])) { g_tex_skipped++; return (void*)gl_noop; }
        /* Creation/binding wrappers (these must write their out-parameters, so they cannot
         * be the no-op). Returning our wrappers keeps GPU resources from being allocated. */
        if (!strcmp(n, "glGenTextures")) return (void*)glGenTextures;
        if (!strcmp(n, "glBindTexture")) return (void*)glBindTexture;
        if (!strcmp(n, "glGenBuffers")) return (void*)glGenBuffers;
        if (!strcmp(n, "glBindBuffer")) return (void*)glBindBuffer;
        if (!strcmp(n, "glBufferData")) return (void*)glBufferData;
        if (!strcmp(n, "glBufferSubData")) return (void*)glBufferSubData;
    }
    return real ? real(name) : NULL;
}

__attribute__((visibility("default")))
void* glXGetProcAddress(const unsigned char* name) {
    return glXGetProcAddressARB(name);
}

/* ---- GLEW-level GPU object creation suppression (headless) --------------
 * The engine's OpenGL backend calls shader/buffer/FBO creation through GLEW function
 * pointers in its .bss (__glew... globals). During startup InitSpriteTypes compiles many
 * pixel/vertex shaders and creates vertex buffers/textures through gallium -> d3d12
 * (D3DKMT wait/allocation samples). With rendering trimmed none of those objects are used,
 * so after glewInit fills the pointers we replace the creation/state functions with benign
 * stubs that keep the engine's handle/status logic happy without touching the GPU. */
static unsigned gl_stub_next_handle(void) {
    static unsigned next = 1;
    unsigned v = next++;
    if (!v) v = next++;
    return v;
}

static unsigned modglCreateProgramObjectARB(void) { return gl_stub_next_handle(); }
static unsigned modglCreateShaderObjectARB(unsigned type) { (void)type; return gl_stub_next_handle(); }
static void modglShaderSourceARB(unsigned s, int n, const char* const* str, const int* len) {
    (void)s; (void)n; (void)str; (void)len;
}
static void modglCompileShaderARB(unsigned s) { (void)s; }
static void modglGetObjectParameterivARB(unsigned o, unsigned pname, int* params) {
    (void)o;
    if (!params) return;
    *params = (pname == 0x8B81u || pname == 0x8B82u) ? 1 : 0;
}
static void modglGetInfoLogARB(unsigned o, int maxLen, int* length, char* log) {
    (void)o;
    if (length) *length = 0;
    if (log && maxLen > 0) log[0] = 0;
}
static void modglGetProgramiv(unsigned p, unsigned pname, int* params) {
    (void)p;
    if (params) *params = (pname == 0x8B82u) ? 1 : 0;
}
static void modglGetProgramInfoLog(unsigned p, int maxLen, int* length, char* log) {
    (void)p;
    if (length) *length = 0;
    if (log && maxLen > 0) log[0] = 0;
}
static void modglAttachObjectARB(unsigned a, unsigned b) { (void)a; (void)b; }
static void modglDetachObjectARB(unsigned a, unsigned b) { (void)a; (void)b; }
static void modglDeleteObjectARB(unsigned o) { (void)o; }
static void modglLinkProgramARB(unsigned p) { (void)p; }
static void modglUseProgramObjectARB(unsigned p) { (void)p; }
static void modglBindAttribLocationARB(unsigned p, unsigned idx, const char* name) {
    (void)p; (void)idx; (void)name;
}
static int modglGetUniformLocationARB(unsigned p, const char* name) { (void)p; (void)name; return -1; }
static void modglUniform1i(int loc, int v) { (void)loc; (void)v; }
static void modglUniform4fvARB(int loc, int count, const float* v) { (void)loc; (void)count; (void)v; }
static void modglEnableVertexAttribArrayARB(unsigned i) { (void)i; }
static void modglDisableVertexAttribArrayARB(unsigned i) { (void)i; }
static void modglVertexAttribPointerARB(unsigned i, int sz, unsigned t, unsigned char norm, int stride, const void* p) {
    (void)i; (void)sz; (void)t; (void)norm; (void)stride; (void)p;
}
static void modglVertexAttribDivisorARB(unsigned i, unsigned d) { (void)i; (void)d; }

static void modglGenIds(int n, unsigned* ids) {
    if (!ids) return;
    for (int i = 0; i < n; i++) ids[i] = gl_stub_next_handle();
}
static void modglGenBuffersARB(int n, unsigned* ids) { g_tex_skipped++; modglGenIds(n, ids); }
static void modglBindBufferARB(unsigned t, unsigned id) { (void)t; (void)id; }
static void modglBufferDataARB(unsigned t, long size, const void* data, unsigned usage) {
    (void)t; (void)size; (void)data; (void)usage; g_tex_skipped++;
}
static void modglDeleteBuffersARB(int n, const unsigned* ids) { (void)n; (void)ids; }
static void modglActiveTextureARB(unsigned u) { (void)u; }
static void modglCompressedTexImage2D(unsigned t, int lvl, unsigned ifmt, int w, int h, int b, int sz, const void* d) {
    (void)t; (void)lvl; (void)ifmt; (void)w; (void)h; (void)b; (void)sz; (void)d; g_tex_skipped++;
}
static void modglCompressedTexSubImage2D(unsigned t, int lvl, int x, int y, int w, int h, unsigned f, int sz, const void* d) {
    (void)t; (void)lvl; (void)x; (void)y; (void)w; (void)h; (void)f; (void)sz; (void)d; g_tex_skipped++;
}
static void modglGenerateMipmap(unsigned t) { (void)t; }
static void modglBindFramebufferEXT(unsigned t, unsigned id) { (void)t; (void)id; }
static void modglBindRenderbufferEXT(unsigned t, unsigned id) { (void)t; (void)id; }
static void modglGenFramebuffersEXT(int n, unsigned* ids) { g_tex_skipped++; modglGenIds(n, ids); }
static void modglGenRenderbuffersEXT(int n, unsigned* ids) { g_tex_skipped++; modglGenIds(n, ids); }
static void modglDeleteFramebuffersEXT(int n, const unsigned* ids) { (void)n; (void)ids; }
static void modglDeleteRenderbuffersEXT(int n, const unsigned* ids) { (void)n; (void)ids; }
static void modglFramebufferTexture2DEXT(unsigned t, unsigned a, unsigned tt, unsigned tex, int lvl) {
    (void)t; (void)a; (void)tt; (void)tex; (void)lvl;
}
static void modglFramebufferRenderbufferEXT(unsigned t, unsigned a, unsigned rt, unsigned rb) {
    (void)t; (void)a; (void)rt; (void)rb;
}
static unsigned modglCheckFramebufferStatusEXT(unsigned t) { (void)t; return 0x8CD5u; /* COMPLETE */ }
static void modglRenderbufferStorageEXT(unsigned t, unsigned f, int w, int h) { (void)t; (void)f; (void)w; (void)h; }
static void modglRenderbufferStorageMultisampleEXT(unsigned t, int s, unsigned f, int w, int h) {
    (void)t; (void)s; (void)f; (void)w; (void)h;
}
static void modglBlitFramebufferEXT(int a, int b, int c, int d, int e, int f, int g, int h, int i, int j) {
    (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; (void)i; (void)j;
}

static void glew_set_ptr(uintptr_t rva, void* fn) {
    uint64_t v = (uint64_t)(uintptr_t)fn;
    patch_mem(g_base + rva, (const unsigned char*)&v, 8);
}

static void gl_patch_glew_ptrs(void) {
    if (!g_base || !g_no_tex) return;
    glew_set_ptr(0x626a098UL, (void*)&modglAttachObjectARB);
    glew_set_ptr(0x626a7d0UL, (void*)&modglBindAttribLocationARB);
    glew_set_ptr(0x626a0a0UL, (void*)&modglCompileShaderARB);
    glew_set_ptr(0x626a0a8UL, (void*)&modglCreateProgramObjectARB);
    glew_set_ptr(0x626a0b0UL, (void*)&modglCreateShaderObjectARB);
    glew_set_ptr(0x626a0b8UL, (void*)&modglDeleteObjectARB);
    glew_set_ptr(0x626a0c0UL, (void*)&modglDetachObjectARB);
    glew_set_ptr(0x626a0e0UL, (void*)&modglGetInfoLogARB);
    glew_set_ptr(0x626a0f0UL, (void*)&modglGetObjectParameterivARB);
    glew_set_ptr(0x6268ae0UL, (void*)&modglGetProgramInfoLog);
    glew_set_ptr(0x6268ae8UL, (void*)&modglGetProgramiv);
    glew_set_ptr(0x626a100UL, (void*)&modglGetUniformLocationARB);
    glew_set_ptr(0x626a118UL, (void*)&modglLinkProgramARB);
    glew_set_ptr(0x626a120UL, (void*)&modglShaderSourceARB);
    glew_set_ptr(0x6268b88UL, (void*)&modglUniform1i);
    glew_set_ptr(0x626a190UL, (void*)&modglUniform4fvARB);
    glew_set_ptr(0x626a1c0UL, (void*)&modglUseProgramObjectARB);
    glew_set_ptr(0x626a5f0UL, (void*)&modglDisableVertexAttribArrayARB);
    glew_set_ptr(0x626a5f8UL, (void*)&modglEnableVertexAttribArrayARB);
    glew_set_ptr(0x626a7c8UL, (void*)&modglVertexAttribPointerARB);
    glew_set_ptr(0x6269b10UL, (void*)&modglVertexAttribDivisorARB);
    glew_set_ptr(0x626a588UL, (void*)&modglBindBufferARB);
    glew_set_ptr(0x626a590UL, (void*)&modglBufferDataARB);
    glew_set_ptr(0x626a5a0UL, (void*)&modglDeleteBuffersARB);
    glew_set_ptr(0x626a5a8UL, (void*)&modglGenBuffersARB);
    glew_set_ptr(0x62689d0UL, (void*)&modglBindBufferARB);
    glew_set_ptr(0x62689d8UL, (void*)&modglBufferDataARB);
    glew_set_ptr(0x62689e8UL, (void*)&modglDeleteBuffersARB);
    glew_set_ptr(0x6268a00UL, (void*)&modglGenBuffersARB);
    glew_set_ptr(0x62686e0UL, (void*)&modglActiveTextureARB);
    glew_set_ptr(0x6269bd8UL, (void*)&modglActiveTextureARB);
    glew_set_ptr(0x62686f8UL, (void*)&modglCompressedTexImage2D);
    glew_set_ptr(0x6268710UL, (void*)&modglCompressedTexSubImage2D);
    glew_set_ptr(0x62697c0UL, (void*)&modglGenerateMipmap);
    glew_set_ptr(0x626b590UL, (void*)&modglBlitFramebufferEXT);
    glew_set_ptr(0x626b5a0UL, (void*)&modglBindFramebufferEXT);
    glew_set_ptr(0x626b5a8UL, (void*)&modglBindRenderbufferEXT);
    glew_set_ptr(0x626b5b0UL, (void*)&modglCheckFramebufferStatusEXT);
    glew_set_ptr(0x626b5b8UL, (void*)&modglDeleteFramebuffersEXT);
    glew_set_ptr(0x626b5c0UL, (void*)&modglDeleteRenderbuffersEXT);
    glew_set_ptr(0x626b5c8UL, (void*)&modglFramebufferRenderbufferEXT);
    glew_set_ptr(0x626b5d8UL, (void*)&modglFramebufferTexture2DEXT);
    glew_set_ptr(0x626b5e8UL, (void*)&modglGenFramebuffersEXT);
    glew_set_ptr(0x626b5f0UL, (void*)&modglGenRenderbuffersEXT);
    glew_set_ptr(0x626b598UL, (void*)&modglRenderbufferStorageMultisampleEXT);
    glew_set_ptr(0x626b620UL, (void*)&modglRenderbufferStorageEXT);
    lg("[le_obs] glew pointers patched\n");
}

/* Baseline GLEW extension availability snapshots captured from the Xvfb+llvmpipe run
 * on Mesa 25.2.8 (GL 4.5 / GLX 1.4). In LE_NO_GL mode glewInit is skipped and these
 * bytes are written directly so every engine branch sees the same feature flags. */
static const char GLEW_GL_FLAGS_HEX[] =
    "01010101010101010101010101010101010100000100010000010000000100000001010001000100010000010000010001000000000000000101000000000000000000000000000000000000000001010101010100010100010101010101010001010101010101010101010101010101010101010101010100010101000101010101010100010101010101010001010101010101010101010101010101010000000101010101010101010101010101010101010101010101010101010000000000010101010101010101010101010101010101010101010101010101010101010101010101010101010101010101000101010101010100000000010000010001000100000101010100000000000101000101010001010000000100000100010000010101010100010101010100010100000000000000010001010100010000010001000100010001000101000101000000010101010101010101010101010001010101010101010100010101010101010101010100000000000000000000010100010000000000000000000101010101010100010100000100010000010000000000000100000100000101000001000000000000000100000000000000000000000000000000010001000000010000000000000001000000000001000000000000000001010001000001000000000000000000000000000000000000000000010000000001010000000000000000000001000000010000000000010100010000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000";
static const char GLEW_GLX_FLAGS_HEX[] =
    "01010101010000010101010101010100000001000101010101010000010101010101000100010000010000000100000000000000010000010001000100000001000101010000";

static int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return 0;
}

static void glew_write_flags_hex(uintptr_t rva, const char* hex) {
    size_t n = strlen(hex) / 2;
    if (!n || !g_base) return;
    uintptr_t addr = g_base + rva;
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) page = 4096;
    uintptr_t start = addr & ~(uintptr_t)(page - 1);
    uintptr_t end = (addr + n + (uintptr_t)page - 1) & ~(uintptr_t)(page - 1);
    if (mprotect((void*)start, end - start, PROT_READ | PROT_WRITE) != 0) return;
    unsigned char* dst = (unsigned char*)addr;
    for (size_t i = 0; i < n; i++) {
        dst[i] = (unsigned char)((hex_nibble(hex[2 * i]) << 4) | hex_nibble(hex[2 * i + 1]));
    }
    mprotect((void*)start, end - start, PROT_READ | PROT_WRITE);
}

static void gl_fill_glew_ptrs(void) {
    if (!g_base || !g_no_gl) return;
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) page = 4096;
    struct { uintptr_t first; size_t count; } blocks[2] = {
        { 0x62686C0UL, 2391 }, /* __glew* GL function pointers */
        { 0x626D3C8UL, 115 },  /* __glewX* GLX function pointers */
    };
    uint64_t fn = (uint64_t)(uintptr_t)&gl_generic_stub;
    for (int b = 0; b < 2; b++) {
        uintptr_t addr = g_base + blocks[b].first;
        size_t bytes = blocks[b].count * 8;
        uintptr_t start = addr & ~(uintptr_t)(page - 1);
        uintptr_t end = (addr + bytes + (uintptr_t)page - 1) & ~(uintptr_t)(page - 1);
        if (mprotect((void*)start, end - start, PROT_READ | PROT_WRITE) != 0) continue;
        uint64_t* q = (uint64_t*)addr;
        for (size_t i = 0; i < blocks[b].count; i++) q[i] = fn;
        mprotect((void*)start, end - start, PROT_READ | PROT_WRITE);
    }
    glew_write_flags_hex(0x626D178UL, GLEW_GL_FLAGS_HEX);   /* __GLEW_* flags, 589 bytes */
    glew_write_flags_hex(0x626D760UL, GLEW_GLX_FLAGS_HEX);  /* __GLXEW_* flags, 70 bytes */
    gl_patch_glew_ptrs();
    lg("[le_obs] no-GL GLEW snapshot installed (glflags=%d glxflags=%d)\n",
       (int)(strlen(GLEW_GL_FLAGS_HEX) / 2), (int)(strlen(GLEW_GLX_FLAGS_HEX) / 2));
}

typedef unsigned (*FnGlewInit)(void);
static FnGlewInit g_glew_init_orig;
static unsigned mod_glew_init(void) {
    if (g_no_gl) {
        gl_fill_glew_ptrs();
        return 0; /* GLEW_OK */
    }
    unsigned r = g_glew_init_orig ? g_glew_init_orig() : 0xFFFFFFFFu;
    gl_patch_glew_ptrs();
    return r;
}

/* Redirect the four glewInit call sites to a helper that patches the GLEW globals after
 * initialization. Call opcodes/targets are validated; exact bytes: E8 rel32 -> glewInit. */
int install_glew_hook(void) {
    if (!g_base || !g_no_tex) return 0;
    g_glew_init_orig = (FnGlewInit)(g_base + 0x453A400UL);
    unsigned char* pg = (unsigned char*)near_alloc(4096);
    if (!pg) return 0;
    emit_tail_stub(pg, (void*)&mod_glew_init);
    static const uint32_t sites[] = { 0x4523670u, 0x4527e78u, 0x452f170u, 0x4533598u };
    int n = 0;
    for (int i = 0; i < 4; i++) {
        uintptr_t s = g_base + sites[i];
        if (*(const unsigned char*)s != 0xE8) continue;
        int32_t rel = 0;
        memcpy(&rel, (const void*)(s + 1), 4);
        if ((uintptr_t)(s + 5 + (int64_t)rel) != g_base + 0x453A400UL) continue;
        int64_t nr = (int64_t)((uintptr_t)pg - (s + 5));
        if (nr < INT32_MIN || nr > INT32_MAX) continue;
        int32_t nr32 = (int32_t)nr;
        if (patch_mem(s + 1, (const unsigned char*)&nr32, 4)) n++;
    }
    if (n) lg("[le_obs] glew init hook sites=%d stub=%p\n", n, (void*)pg);
    return n;
}

/* ---- complete headless: SDL window/video stubs --------------------------
 * SDL is statically linked into the binary; its exported entry points are jump
 * stubs that read a function pointer from a table. We replace the slots for the
 * video/window/event/GL-context subset with deterministic stubs. SDL_GetTicks,
 * SDL_GetTicks64 and SDL_Delay are deliberately left untouched so pacing works. */
static void sdl_noop(void) {}
static int sdl_ret0(void) { return 0; }
static int sdl_ret1(void) { return 1; }
static void* sdl_ret_nonnull(void) { return (void*)0x3000; }
static const char* sdl_get_error(void) { return ""; }
static const char* sdl_get_video_driver(void) { return "dummy"; }
static void* sdl_create_window(const char* title, int x, int y, int w, int h, unsigned flags) {
    (void)title; (void)x; (void)y; (void)w; (void)h; (void)flags;
    return (void*)0x1000;
}
static unsigned sdl_get_window_id(void* win) { (void)win; return 1; }
static int sdl_get_window_size(void* win, int* w, int* h) {
    (void)win;
    if (w) *w = 1280;
    if (h) *h = 720;
    return 0;
}
static int sdl_get_window_position(void* win, int* x, int* y) {
    (void)win;
    if (x) *x = 0;
    if (y) *y = 0;
    return 0;
}
static unsigned sdl_get_window_flags(void* win) {
    (void)win;
    return 0x207u; /* SDL_WINDOW_FULLSCREEN | OPENGL | SHOWN | INPUT_FOCUS */
}
static int sdl_get_display_bounds(int display, void* rect) {
    (void)display;
    if (rect) {
        memset(rect, 0, 16);
        int* p = (int*)rect;
        p[2] = 1280; p[3] = 720;
    }
    return 0;
}
static int sdl_fill_display_mode(void* mode) {
    if (!mode) return -1;
    memset(mode, 0, 24);
    int* p = (int*)mode;
    p[0] = 0x16362004; /* SDL_PIXELFORMAT_RGB888 */
    p[1] = 1280; p[2] = 720; p[3] = 60;
    return 0;
}
static int sdl_get_desktop_display_mode(int display, void* mode) {
    (void)display;
    return sdl_fill_display_mode(mode);
}
static int sdl_get_display_mode(int display, int idx, void* mode) {
    (void)display; (void)idx;
    return sdl_fill_display_mode(mode);
}
static int sdl_gl_get_attribute(int attr, int* value) {
    (void)attr;
    if (value) *value = 0;
    return 0;
}
static unsigned sdl_get_rel_mouse(int* x, int* y) {
    if (x) *x = 0;
    if (y) *y = 0;
    return 0;
}

static int patch_sdl_slot(uintptr_t rva, void* fn, const char* name) {
    unsigned char* p = (unsigned char*)(g_base + rva);
    int32_t disp = 0;
    uintptr_t slot = 0;
    if (p[0] == 0xff && p[1] == 0x25) {
        memcpy(&disp, p + 2, 4);
        slot = rva + 6 + (int64_t)disp;
    } else if (p[0] == 0x48 && p[1] == 0x8b && p[2] == 0x05 &&
               p[7] == 0xff && p[8] == 0xe0) {
        memcpy(&disp, p + 3, 4);
        slot = rva + 7 + (int64_t)disp;
    } else {
        lg("[le_obs] sdl slot %s rva=0x%lx unexpected stub bytes %02x %02x %02x\n",
           name, (unsigned long)rva, p[0], p[1], p[2]);
        return 0;
    }
    uint64_t v = (uint64_t)(uintptr_t)fn;
    if (!patch_mem(g_base + slot, (const unsigned char*)&v, 8)) return 0;
    return 1;
}

int install_sdl_hooks(void) {
    if (!g_base || !g_no_gl) return 0;
    static const struct { uintptr_t rva; void* fn; const char* name; } tbl[] = {
        { 0x3DF40B0UL, (void*)sdl_ret0, "SDL_Init" },
        { 0x3DF40C0UL, (void*)sdl_ret0, "SDL_InitSubSystem" },
        { 0x3DF40D0UL, (void*)sdl_noop, "SDL_QuitSubSystem" },
        { 0x3DF40F0UL, (void*)sdl_noop, "SDL_Quit" },
        { 0x3DF4460UL, (void*)sdl_get_error, "SDL_GetError" },
        { 0x3DF4490UL, (void*)sdl_noop, "SDL_PumpEvents" },
        { 0x3DF44A0UL, (void*)sdl_ret0, "SDL_PeepEvents" },
        { 0x3DF44E0UL, (void*)sdl_noop, "SDL_FlushEvents" },
        { 0x3DF44F0UL, (void*)sdl_ret0, "SDL_PollEvent" },
        { 0x3DF4500UL, (void*)sdl_ret0, "SDL_WaitEvent" },
        { 0x3DF4520UL, (void*)sdl_ret0, "SDL_PushEvent" },
        { 0x3DF4CC0UL, (void*)sdl_get_rel_mouse, "SDL_GetRelativeMouseState" },
        { 0x3DF4D00UL, (void*)sdl_ret_nonnull, "SDL_CreateCursor" },
        { 0x3DF4D30UL, (void*)sdl_noop, "SDL_SetCursor" },
        { 0x3DF4D60UL, (void*)sdl_noop, "SDL_FreeCursor" },
        { 0x3DF4D70UL, (void*)sdl_ret0, "SDL_ShowCursor" },
        { 0x3DF5C70UL, (void*)sdl_get_video_driver, "SDL_GetCurrentVideoDriver" },
        { 0x3DF5C80UL, (void*)sdl_ret1, "SDL_GetNumVideoDisplays" },
        { 0x3DF5CA0UL, (void*)sdl_get_display_bounds, "SDL_GetDisplayBounds" },
        { 0x3DF5CB0UL, (void*)sdl_ret1, "SDL_GetNumDisplayModes" },
        { 0x3DF5CC0UL, (void*)sdl_get_display_mode, "SDL_GetDisplayMode" },
        { 0x3DF5CD0UL, (void*)sdl_get_desktop_display_mode, "SDL_GetDesktopDisplayMode" },
        { 0x3DF5D00UL, (void*)sdl_ret0, "SDL_GetWindowDisplayIndex" },
        { 0x3DF5D40UL, (void*)sdl_create_window, "SDL_CreateWindow" },
        { 0x3DF5D60UL, (void*)sdl_get_window_id, "SDL_GetWindowID" },
        { 0x3DF5D70UL, (void*)sdl_ret_nonnull, "SDL_GetWindowFromID" },
        { 0x3DF5D80UL, (void*)sdl_get_window_flags, "SDL_GetWindowFlags" },
        { 0x3DF5D90UL, (void*)sdl_noop, "SDL_SetWindowTitle" },
        { 0x3DF5DF0UL, (void*)sdl_get_window_position, "SDL_GetWindowPosition" },
        { 0x3DF5E00UL, (void*)sdl_noop, "SDL_SetWindowSize" },
        { 0x3DF5E10UL, (void*)sdl_get_window_size, "SDL_GetWindowSize" },
        { 0x3DF5E70UL, (void*)sdl_noop, "SDL_ShowWindow" },
        { 0x3DF5E80UL, (void*)sdl_noop, "SDL_HideWindow" },
        { 0x3DF5E90UL, (void*)sdl_noop, "SDL_RaiseWindow" },
        { 0x3DF5EA0UL, (void*)sdl_noop, "SDL_MaximizeWindow" },
        { 0x3DF5EC0UL, (void*)sdl_noop, "SDL_RestoreWindow" },
        { 0x3DF5ED0UL, (void*)sdl_noop, "SDL_SetWindowFullscreen" },
        { 0x3DF5F10UL, (void*)sdl_noop, "SDL_SetWindowGrab" },
        { 0x3DF5F70UL, (void*)sdl_noop, "SDL_DestroyWindow" },
        { 0x3DF5FB0UL, (void*)sdl_ret0, "SDL_GL_LoadLibrary" },
        { 0x3DF5FF0UL, (void*)sdl_ret0, "SDL_GL_SetAttribute" },
        { 0x3DF6000UL, (void*)sdl_gl_get_attribute, "SDL_GL_GetAttribute" },
        { 0x3DF6010UL, (void*)sdl_ret_nonnull, "SDL_GL_CreateContext" },
        { 0x3DF6020UL, (void*)sdl_ret0, "SDL_GL_MakeCurrent" },
        { 0x3DF6050UL, (void*)sdl_get_window_size, "SDL_GL_GetDrawableSize" },
        { 0x3DF6060UL, (void*)sdl_ret0, "SDL_GL_SetSwapInterval" },
        { 0x3DF6070UL, (void*)sdl_ret0, "SDL_GL_GetSwapInterval" },
        { 0x3DF6080UL, (void*)sdl_noop, "SDL_GL_SwapWindow" },
        { 0x3DF6090UL, (void*)sdl_noop, "SDL_GL_DeleteContext" },
        { 0x3DF6150UL, (void*)sdl_ret0, "SDL_CaptureMouse" },
        { 0x3DF6170UL, (void*)sdl_get_rel_mouse, "SDL_GetGlobalMouseState" },
        { 0x3DF62A0UL, (void*)sdl_ret0, "SDL_SetWindowResizable" },
    };
    int ok = 0, fail = 0;
    for (size_t i = 0; i < sizeof(tbl) / sizeof(tbl[0]); i++) {
        if (patch_sdl_slot(tbl[i].rva, tbl[i].fn, tbl[i].name)) ok++;
        else fail++;
    }
    lg("[le_obs] SDL headless hooks installed ok=%d fail=%d\n", ok, fail);
    return ok;
}

/* ---- optional asset blocking -------------------------------------------
 * LE_BLOCK_EXTS=".mesh,.anim,.bank,.ogg" makes the engine see ENOENT for those files: the
 * PDX VFS already tolerates missing optional assets (it probes many), so this skips reading
 * meshes/animations/audio entirely instead of loading them into RAM. */
static int path_blocked(const char* path) {
    if (!path) return 0;
    if (g_block_n) {
        const char* dot = strrchr(path, '.');
        if (dot) {
            for (int i = 0; i < g_block_n; i++)
                if (!strcasecmp(dot, g_block[i])) { g_blocked++; return 1; }
        }
    }
    for (int i = 0; i < g_bdir_n; i++)
        if (strstr(path, g_bdirs[i])) { g_blocked++; return 1; }
    return 0;
}

typedef int (*openat_fn)(int, const char*, int, ...);
typedef int (*open_fn)(const char*, int, ...);

__attribute__((visibility("default")))
int openat(int dirfd, const char* path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (path_blocked(path)) { errno = ENOENT; return -1; }
    static openat_fn real;
    if (!real) real = (openat_fn)dlsym(RTLD_NEXT, "openat");
    if (!real) return (int)syscall(SYS_openat, dirfd, path, flags, mode);
    return real(dirfd, path, flags, mode);
}

__attribute__((visibility("default")))
int open(const char* path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (path_blocked(path)) { errno = ENOENT; return -1; }
    static open_fn real;
    if (!real) real = (open_fn)dlsym(RTLD_NEXT, "open");
    if (!real) return (int)syscall(SYS_openat, AT_FDCWD, path, flags, mode);
    return real(path, flags, mode);
}

__attribute__((visibility("default")))
int openat64(int dirfd, const char* path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (path_blocked(path)) { errno = ENOENT; return -1; }
    static openat_fn real;
    if (!real) real = (openat_fn)dlsym(RTLD_NEXT, "openat64");
    if (!real) return (int)syscall(SYS_openat, dirfd, path, flags, mode);
    return real(dirfd, path, flags, mode);
}

__attribute__((visibility("default")))
int open64(const char* path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (path_blocked(path)) { errno = ENOENT; return -1; }
    static open_fn real;
    if (!real) real = (open_fn)dlsym(RTLD_NEXT, "open64");
    if (!real) return (int)syscall(SYS_openat, AT_FDCWD, path, flags, mode);
    return real(path, flags, mode);
}


void le_headless_boot(void) {
    const char* ng = getenv("LE_NO_GL");
    if (ng && *ng && *ng != '0') {
        g_no_gl = 1;
        g_no_tex = 1;
    }
    const char* nt = getenv("LE_NO_TEX");
    if (nt && *nt && *nt != '0') g_no_tex = 1;
    if (g_no_tex) install_glew_hook();
    if (g_no_gl) install_sdl_hooks();
    const char* be = getenv("LE_BLOCK_EXTS");
    if (be && *be) {
        char buf[256];
        snprintf(buf, sizeof buf, "%s", be);
        char* save = NULL;
        for (char* tok = strtok_r(buf, ",; ", &save); tok && g_block_n < 12;
             tok = strtok_r(NULL, ",; ", &save)) {
            if (tok[0] != '.') continue;
            snprintf(g_block[g_block_n], sizeof g_block[0], "%s", tok);
            g_block_n++;
        }
        lg("[le_obs] block exts n=%d\\n", g_block_n);
    }
    const char* bd = getenv("LE_BLOCK_DIRS");
    if (bd && *bd) {
        char buf[512];
        snprintf(buf, sizeof buf, "%s", bd);
        char* save = NULL;
        for (char* tok = strtok_r(buf, ";,", &save); tok && g_bdir_n < 8;
             tok = strtok_r(NULL, ";,", &save)) {
            snprintf(g_bdirs[g_bdir_n], sizeof g_bdirs[0], "%s", tok);
            g_bdir_n++;
        }
        lg("[le_obs] block dirs n=%d\\n", g_bdir_n);
    }
}
