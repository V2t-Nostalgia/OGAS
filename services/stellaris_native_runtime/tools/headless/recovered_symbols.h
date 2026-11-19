// OGAS exact-image symbol recovery extension to stellar-headless (GPL-3.0).
// The game image is never patched on disk or assigned a synthetic identity.
#include <openssl/sha.h>
#include OGAS_RECOVERED_SYMBOLS

static int resolve_recovered_symbols(struct symreq *reqs, const uint8_t *image,
                                     size_t image_size) {
    unsigned char digest[SHA256_DIGEST_LENGTH];
    if (!SHA256(image, image_size, digest) ||
        memcmp(digest, ogas_recovered_sha256, sizeof digest) != 0) {
        hlog("recovered symbols: exact ELF SHA-256 mismatch");
        return -1;
    }
    for (struct symreq *r = reqs; r->name; ++r) {
        for (size_t i = 0; i < sizeof ogas_recovered_symbols /
                                      sizeof ogas_recovered_symbols[0]; ++i) {
            if (!strcmp(r->name, ogas_recovered_symbols[i].name)) {
                *r->out = g_base + ogas_recovered_symbols[i].rva;
                break;
            }
        }
    }
    return 0;
}
