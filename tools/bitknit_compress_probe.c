// Research-only bridge for Granny 2.11.8 file-section compression.
//
// This helper loads an external granny2.dll at runtime, calls exported public
// compression APIs, and writes the resulting compressed bytes. No vendor code
// or binaries are embedded here.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

typedef void granny_file_writer;
typedef void granny_file_compressor;

typedef granny_file_writer *(__stdcall *create_memory_writer_fn)(int32_t block_size, int32_t initial_capacity);
typedef granny_file_compressor *(__stdcall *begin_file_compression_fn)(
    uint32_t expanded_data_size,
    int32_t contents_count,
    int32_t compression_type,
    int32_t writing_for_reversed_platform,
    granny_file_writer *writer);
typedef int32_t (__stdcall *compress_contents_of_memory_fn)(
    granny_file_compressor *compressor,
    int32_t buffer_size,
    const void *buffer);
typedef int32_t (__stdcall *end_file_compression_fn)(
    granny_file_compressor *compressor,
    uint32_t *compressed_size);
typedef int32_t (__stdcall *steal_memory_writer_buffer_fn)(
    granny_file_writer *writer,
    uint8_t **buffer,
    int32_t *buffer_size);
typedef void (__stdcall *free_memory_writer_buffer_fn)(uint8_t *buffer);

static void *must_get(HMODULE dll, const char *name)
{
    void *proc = (void *)GetProcAddress(dll, name);
    if (!proc) {
        fprintf(stderr, "missing export: %s\n", name);
        exit(2);
    }
    return proc;
}

static uint8_t *read_file(const char *path, uint32_t *size_out)
{
    FILE *f = fopen(path, "rb");
    long size;
    uint8_t *data;
    if (!f) {
        fprintf(stderr, "open input failed: %s\n", path);
        exit(3);
    }
    if (fseek(f, 0, SEEK_END) != 0) {
        fprintf(stderr, "seek input failed\n");
        exit(3);
    }
    size = ftell(f);
    if (size < 0) {
        fprintf(stderr, "tell input failed\n");
        exit(3);
    }
    if (fseek(f, 0, SEEK_SET) != 0) {
        fprintf(stderr, "rewind input failed\n");
        exit(3);
    }
    data = (uint8_t *)malloc((size_t)size ? (size_t)size : 1);
    if (!data) {
        fprintf(stderr, "malloc input failed\n");
        exit(3);
    }
    if (size && fread(data, 1, (size_t)size, f) != (size_t)size) {
        fprintf(stderr, "read input failed\n");
        exit(3);
    }
    fclose(f);
    *size_out = (uint32_t)size;
    return data;
}

static void write_file(const char *path, const uint8_t *data, uint32_t size)
{
    FILE *f = fopen(path, "wb");
    if (!f) {
        fprintf(stderr, "open output failed: %s\n", path);
        exit(4);
    }
    if (size && fwrite(data, 1, size, f) != size) {
        fprintf(stderr, "write output failed\n");
        exit(4);
    }
    fclose(f);
}

int main(int argc, char **argv)
{
    HMODULE dll;
    create_memory_writer_fn create_writer;
    begin_file_compression_fn begin_compress;
    compress_contents_of_memory_fn compress_memory;
    end_file_compression_fn end_compress;
    steal_memory_writer_buffer_fn steal_buffer;
    free_memory_writer_buffer_fn free_buffer;
    uint8_t *input;
    uint32_t input_size;
    uint32_t compressed_size = 0;
    uint8_t *writer_buffer = NULL;
    int32_t writer_buffer_size = 0;
    granny_file_writer *writer;
    granny_file_compressor *compressor;
    int32_t compression_type = 4; // GrannyBitKnit2Compression
    int32_t contents_count = 1;

    if (argc < 4 || argc > 6) {
        fprintf(stderr, "usage: %s granny2.dll input.bin output.bin [compression_type] [contents_count]\n", argv[0]);
        return 1;
    }
    if (argc >= 5) {
        compression_type = (int32_t)strtol(argv[4], NULL, 0);
    }
    if (argc >= 6) {
        contents_count = (int32_t)strtol(argv[5], NULL, 0);
    }

    dll = LoadLibraryA(argv[1]);
    if (!dll) {
        fprintf(stderr, "LoadLibrary failed: %s\n", argv[1]);
        return 2;
    }

    create_writer = (create_memory_writer_fn)must_get(dll, "_GrannyCreateMemoryFileWriterWithInitialCapacity@8");
    begin_compress = (begin_file_compression_fn)must_get(dll, "_GrannyBeginFileCompression@20");
    compress_memory = (compress_contents_of_memory_fn)must_get(dll, "_GrannyCompressContentsOfMemory@12");
    end_compress = (end_file_compression_fn)must_get(dll, "_GrannyEndFileCompression@8");
    steal_buffer = (steal_memory_writer_buffer_fn)must_get(dll, "_GrannyStealMemoryWriterBuffer@12");
    free_buffer = (free_memory_writer_buffer_fn)must_get(dll, "_GrannyFreeMemoryWriterBuffer@4");

    input = read_file(argv[2], &input_size);
    writer = create_writer(65536, (int32_t)(input_size + 1024));
    if (!writer) {
        fprintf(stderr, "CreateMemoryFileWriter failed\n");
        return 5;
    }
    compressor = begin_compress(input_size, contents_count, compression_type, 0, writer);
    if (!compressor) {
        fprintf(stderr, "BeginFileCompression failed\n");
        return 5;
    }
    if (!compress_memory(compressor, (int32_t)input_size, input)) {
        fprintf(stderr, "CompressContentsOfMemory failed\n");
        return 5;
    }
    if (!end_compress(compressor, &compressed_size)) {
        fprintf(stderr, "EndFileCompression failed\n");
        return 5;
    }
    if (!steal_buffer(writer, &writer_buffer, &writer_buffer_size)) {
        fprintf(stderr, "StealMemoryWriterBuffer failed\n");
        return 5;
    }
    if (compressed_size > (uint32_t)writer_buffer_size) {
        fprintf(stderr, "compressed size %u > writer buffer size %d\n", compressed_size, writer_buffer_size);
        return 5;
    }

    write_file(argv[3], writer_buffer, compressed_size);
    fprintf(stdout, "ok input=%u compressed=%u writer_buffer=%d type=%d contents=%d\n",
            input_size, compressed_size, writer_buffer_size, compression_type, contents_count);

    free(input);
    free_buffer(writer_buffer);
    return 0;
}
