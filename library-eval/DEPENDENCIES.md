# Source dependency inventory

Final state after the 2026-11-22 dependency closure. The matrix has 32
libraries: the original 25 plus seven source providers (zlib, xz/liblzma,
bzip2, Nettle, ACL, attr, libjpeg-turbo). Every edge below was taken from the
selected per-cell manifest (`components`, `outputs[].needed`) and re-checked
with `readelf -d`: 660 driver/library outputs over six cells, zero mismatches
with the manifest NEEDED lists.

[32-library index](/mnt/server-storage/lin/library-eval-20261120/decisions-20261122/summary.json) ·
[Configure/CMake inventory](/mnt/server-storage/lin/library-eval-20261120/dependency-audit/audit-20261122.json) ·
[Previous 25-library index](/mnt/server-storage/lin/library-eval-20261120/decisions-20261121/summary.json)

Only glibc and toolchain runtime sonames stay external: `libc.so.6`,
`libm.so.6`, `libpthread.so.0`, `libdl.so.2`, `librt.so.1`, `libgcc_s.so.1`,
`libstdc++.so.6` and the `ld-linux*` loader. Every other non-toolchain
dependency is a source-built component from this matrix.

## Final per-library edges

"Direct" means the main shared library or its evaluated driver NEEDs the
provider; "closure" is the full transitive source-built set in the cell. A
union over the six cells is shown; compiler differences are called out.

| Library | Selected shared targets | Direct source-built dependency edges | Full source-built closure |
|---|---|---|---|
| acl | libacl.so.1 | attr (libattr.so.1) — Clang only | attr — Clang only |
| attr | libattr.so.1 | none | none |
| brotli | libbrotlicommon.so.1, libbrotlidec.so.1, libbrotlienc.so.1 | none | none |
| bzip2 | libbz2.so.1.0 | none | none |
| c-ares | libcares.so.2 | none | none |
| cjson | libcjson.so.1 | none | none |
| expat | libexpat.so.1 | none | none |
| freetype | libfreetype.so.6 | brotli (libbrotlidec.so.1), bzip2 (libbz2.so.1.0), libpng (libpng16.so.16), zlib (libz.so.1) | brotli, bzip2, libpng, zlib |
| harfbuzz | libharfbuzz.so | freetype (libfreetype.so.6) | brotli, bzip2, freetype, libpng, zlib |
| http-parser | libhttp_parser.so.2.9 | none | none |
| jsmn | static | none | none |
| libarchive | libarchive.so.13 | acl (libacl.so.1), bzip2 (libbz2.so.1.0), expat (libexpat.so.1), lz4 (liblz4.so.1), nettle (libnettle.so.9), xz (liblzma.so.5), zlib (libz.so.1), zstd (libzstd.so.1); libxml2 (libxml2.so.16) — Clang only | acl, bzip2, expat, lz4, nettle, xz, zlib, zstd; + attr, libxml2 under Clang |
| libhtp | libhtp.so.2 | zlib (libz.so.1) | zlib |
| libjpeg-turbo | libjpeg.so.62 | none | none |
| libpng | libpng16.so.16 | zlib (libz.so.1) | zlib |
| libssh | libssh.so.4 | openssl (libcrypto.so.4) | openssl |
| libwebp | libsharpyuv.so.0, libwebp.so.7, libwebpdemux.so.2 | libpng (libpng16.so.16); libjpeg-turbo (libjpeg.so.62) — Clang only | libpng, zlib; + libjpeg-turbo under Clang |
| libxml2 | libxml2.so.16 | none | none |
| libyaml | libyaml-0.so.1 | none | none |
| llhttp | libllhttp.so.9.4 | none | none |
| lz4 | liblz4.so.1 | none | none |
| mbedtls | static | none | none |
| nettle | libnettle.so.9 | none | none |
| nghttp2 | libnghttp2.so.14 | none | none |
| openssl | libcrypto.so.4, libssl.so.4 | none | none |
| opus | libopus.so.0 | none | none |
| pcre2 | libpcre2-8.so.0, libpcre2-posix.so.3 | bzip2 (libbz2.so.1.0), zlib (libz.so.1) | bzip2, zlib |
| quickjs | static | none | none |
| xz | liblzma.so.5 | none | none |
| yyjson | static | none | none |
| zlib | libz.so.1 | none | none |
| zstd | libzstd.so.1 | none | none |

Compiler differences are all Android-style `--as-needed` drops on GCC: ACL's
attr link, libarchive's libxml2 link and WebP's libjpeg link are retained in
the Clang ELF closure and dropped by GCC. Each cell is internally consistent;
no undeclared non-toolchain SONAME appears in any selected cell.

## Source providers

| Provider | Release | Role | Attacker-input driver | Own edges |
|---|---|---|---|---|
| zlib | 1.4 | DEFLATE codec used by libpng, libhtp, libarchive, FreeType and PCRE2 | `zlib-inflate` (bounded standalone inflate) | none |
| xz | 5.8.4 | liblzma XZ decoding for libarchive | `xz-decode` (tagged single-thread fuzz target) | none |
| bzip2 | 1.0.8 | bzip2 decoding for libarchive, FreeType and PCRE2 | `bzip2-shared` (upstream decompression CLI) | none |
| Nettle | 4.0 | libarchive crypto/Base64 backend | `nettle-base64` (public Base64 decoder) | none |
| ACL | 2.3.2 | libarchive ACL support | `acl-text` (public ACL text parser) | attr (Clang only) |
| attr | 2.5.2 | ACL/xattr support for ACL and libarchive | `attr-text` (attribute permission-selection API) | none |
| libjpeg-turbo | 3.2.1 | WebP utility JPEG link | `jpeg-decode` (tagged libjpeg input target) | none |

All seven providers use their upstream release, project-default flags, a
shared build on all three ISAs, and a fixed 24-input seed corpus.

## Notes and judgement calls

- **libarchive / libxml2.** The configure step discovers the staged libxml2 and
  the Clang build keeps `libxml2.so.16` in the evaluated target. GCC's
  `--as-needed` drops it. Expat is linked by both compilers. This is retained,
  not forced.
- **nghttp2 / libxml2.** nghttp2 discovers the staged libxml2 for its utility
  build, but the evaluated library-only driver has no `libxml2` ELF NEEDED.
  There is therefore no nghttp2 edge in the final table.
- **WebP.** PNG and JPEG are the only image providers. TIFF/GIF remain out.
  The Clang driver retains `libjpeg.so.62`; GCC drops it. No `libtiff`,
  `libgif` or SDL dependency appears in any selected cell.
- **FreeType / HarfBuzz cycle.** Broken the Debian/Ubuntu way: FreeType is
  built without HarfBuzz, HarfBuzz is built with FreeType. HarfBuzz's closure
  consequently contains FreeType, Brotli, bzip2, libpng and zlib.
- **libhtp LZMA.** libhtp's LZMA is its bundled `htp/lzma/` copy, not an
  external edge. Its only external non-toolchain edge is zlib.
- **Static libraries.** jsmn, QuickJS, Mbed TLS and yyjson have no
  non-toolchain NEEDED entry on any ISA/compiler. Their drivers link only the
  toolchain runtime.
- **Owner annotation.** Some early manifests left `components[].owner` null.
  These were resolved from `manifest.library` for the library's own DSOs and
  from the recipe SONAME index for staged dependencies. The index records
  `owner_source` for every component. No stripped hash is available for the
  new dependency cells because the rewriter staging was not rerun for them.
- **Approved settings kept.** libssh keeps GSSAPI and zlib off; HarfBuzz keeps
  GLib/ICU/Graphite off; libxml2 keeps ICU off.
