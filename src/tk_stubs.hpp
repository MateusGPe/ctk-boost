#pragma once

// Minimal Tcl/Tk 8.6 <-> 9.0+ stubs initialization adapted from ../tkblend/src/platform_compat.h

#ifndef USE_TCL_STUBS
#define USE_TCL_STUBS 1
#endif
#ifndef USE_TK_STUBS
#define USE_TK_STUBS 1
#endif

#include <tcl.h>
#include <tk.h>

namespace ctk_boost {

inline constexpr int kTclStubMagic86 = static_cast<int>(0xFCA3BACF);
inline constexpr int kTclStubMagic90 = static_cast<int>(0xFCA3BAD3);

struct TkStubInfoShim {
    int magic;
    const struct TkStubs* tkStubsPtr;
    const struct TkPlatStubs* tkPlatStubsPtr;
    const struct TkIntStubs* tkIntStubsPtr;
};

inline int init_tk_stubs(Tcl_Interp* interp) {
    if (!interp) {
        return TCL_ERROR;
    }

#ifdef USE_TCL_STUBS
    if (Tcl_InitStubs(interp, "8.6-", 0) == nullptr &&
        Tcl_InitStubs(interp, "8.6", 0) == nullptr) {
        struct InterpHeader {
            void* result;
            void* freeProc;
            int errorLine;
            const struct TclStubs* stubTable;
        };
        const struct TclStubs* stubs =
            reinterpret_cast<const InterpHeader*>(interp)->stubTable;
        if (!stubs ||
            (stubs->magic != kTclStubMagic86 && stubs->magic != kTclStubMagic90)) {
            return TCL_ERROR;
        }
        tclStubsPtr = const_cast<struct TclStubs*>(stubs);
        void* pkg_data = nullptr;
        const char* ver = tclStubsPtr->tcl_PkgRequireEx(interp, "Tcl", "8.6-", 0, &pkg_data);
        if (!ver) {
            ver = tclStubsPtr->tcl_PkgRequireEx(interp, "Tcl", "8.6", 0, &pkg_data);
            if (!ver) return TCL_ERROR;
        }
        if (stubs->magic == kTclStubMagic90 && pkg_data) {
            tclStubsPtr = reinterpret_cast<struct TclStubs*>(pkg_data);
        }
    }
#endif

#ifdef USE_TK_STUBS
    if (Tk_InitStubs(interp, "8.6-", 0) == nullptr &&
        Tk_InitStubs(interp, "8.6", 0) == nullptr) {
        if (!tclStubsPtr) return TCL_ERROR;
        void* pkg_data = nullptr;
        const char* ver = tclStubsPtr->tcl_PkgRequireEx(interp, "Tk", "8.6-", 0, &pkg_data);
        if (!ver) {
            ver = tclStubsPtr->tcl_PkgRequireEx(interp, "Tk", "8.6", 0, &pkg_data);
            if (!ver) return TCL_ERROR;
        }
        if (!pkg_data) return TCL_ERROR;
        const auto* tk_info = reinterpret_cast<const TkStubInfoShim*>(pkg_data);
        tkStubsPtr = const_cast<struct TkStubs*>(tk_info->tkStubsPtr);
#if defined(_WIN32) || defined(__CYGWIN__)
        tkPlatStubsPtr = const_cast<struct TkPlatStubs*>(tk_info->tkPlatStubsPtr);
#endif
    }
#endif

    return TCL_OK;
}

} // namespace ctk_boost
