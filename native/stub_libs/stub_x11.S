/* Minimal libX11.so.6 stub for headless: only satisfies DT_NEEDED.
 * lible_obs.so (LD_PRELOAD) provides headless XQueryPointer; crash-report-only
 * XGetImage/XGetWindowAttributes are disabled in headless mode. */
.text
.globl XGetImage
.type XGetImage,@function
XGetImage:
    xor %eax,%eax
    ret
.size XGetImage,.-XGetImage

.globl XGetWindowAttributes
.type XGetWindowAttributes,@function
XGetWindowAttributes:
    xor %eax,%eax
    ret
.size XGetWindowAttributes,.-XGetWindowAttributes

.globl XQueryPointer
.type XQueryPointer,@function
XQueryPointer:
    xor %eax,%eax
    ret
.size XQueryPointer,.-XQueryPointer

.section .note.GNU-stack,"",@progbits