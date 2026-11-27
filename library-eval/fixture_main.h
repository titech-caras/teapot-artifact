/* Standalone entry point for upstream LLVMFuzzerTestOneInput targets. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#ifdef __cplusplus
extern "C" {
#endif
int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);
int LLVMFuzzerInitialize(int *argc, char ***argv) __attribute__((weak));
#ifdef __cplusplus
}
#endif

int main(int argc, char **argv)
{
    const long maximum_fixture_size = 4 * 1024 * 1024;
    if (argc != 2)
        return 2;
    if (LLVMFuzzerInitialize && LLVMFuzzerInitialize(&argc, &argv))
        return 2;
    FILE *stream = fopen(argv[1], "rb");
    if (!stream)
        return 2;
    if (fseek(stream, 0, SEEK_END)) {
        fclose(stream);
        return 2;
    }
    const long length = ftell(stream);
    if (length < 0 || length > maximum_fixture_size || fseek(stream, 0, SEEK_SET)) {
        fclose(stream);
        return 2;
    }
    uint8_t *data = (uint8_t *)malloc((size_t)length + 1);
    if (!data) {
        fclose(stream);
        return 2;
    }
    const size_t size = fread(data, 1, (size_t)length, stream);
    fclose(stream);
    if (size != (size_t)length) {
        free(data);
        return 2;
    }
    data[size] = 0;
    int status = LLVMFuzzerTestOneInput(data, size);
    free(data);
    return status != 0;
}
