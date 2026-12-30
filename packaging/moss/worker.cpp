// The pinned OpenMOSS sampler and batch helpers have internal linkage in its CLI.
#define main moss_cli_main
#include "moss-tts.cpp"
#undef main

#include <fcntl.h>
#include <filesystem>
#include <io.h>

static void send_line(const std::string & line) {
    if (puts(line.c_str()) < 0 || fflush(stdout) != 0) {
        throw std::runtime_error("voice pipe closed");
    }
}

static void emit_frame(const moss_delay_state & state, const moss_delay_config & cfg) {
    // Channel c for frame t arrives at step t+c. Only emit complete frames.
    const size_t start = state.audio_frames() - cfg.n_vq;
    std::ostringstream row;
    row << "FRAME";
    uint32_t padding = 0;
    for (uint32_t c = 0; c < cfg.n_vq; ++c) {
        const auto code = state.audio_frame_ptr(start + c)[c];
        padding += code == cfg.audio_pad_code;
        row << ' ' << code;
    }
    if (padding == 0) send_line(row.str());
    else if (padding != cfg.n_vq) throw std::runtime_error("incomplete audio frame");
}

static void generate(llama_context * ctx, const moss_delay_config & cfg, int32_t vocab,
                     uint32_t rows, uint32_t limit, uint32_t seed) {
    if (!rows || rows > 1024 || !limit || limit > 1024) throw std::runtime_error("invalid request length");
    std::vector<llama_token> prompt(rows * cfg.packed_stride());
    if (fread(prompt.data(), sizeof(llama_token), prompt.size(), stdin) != prompt.size()) {
        throw std::runtime_error("incomplete prompt");
    }
    for (size_t i = 0; i < prompt.size(); ++i) {
        if (prompt[i] < 0 || prompt[i] >= (i % cfg.packed_stride() ? cfg.audio_pad_code + 1 : vocab)) {
            throw std::runtime_error("invalid prompt code");
        }
    }
    llama_memory_clear(llama_get_memory(ctx), true);
    auto batch = moss_batch_from_packed_rows(prompt, 0, rows, cfg, 0, true);
    if (llama_decode(ctx, batch.batch) != 0) throw std::runtime_error("prompt decode failed");
    auto state = moss_init_delay_state(prompt, cfg);
    moss_rng rng(seed);
    for (uint32_t step = 0; step < limit; ++step) {
        const float * logits = llama_get_logits_ith(ctx, -1);
        if (!logits) throw std::runtime_error("missing logits");
        const float * audio = logits + vocab;
        const auto next = moss_delay_step(state, {logits, audio}, {audio, audio + cfg.n_vq * moss_audio_vocab_with_pad(cfg)},
                                          moss_sampling_config{}, cfg, rng);
        if (step + 1 >= cfg.n_vq) emit_frame(state, cfg);
        if (state.is_stopping) return;
        auto token = moss_batch_from_packed_rows(next, 0, 1, cfg, rows + step, true);
        if (llama_decode(ctx, token.batch) != 0) throw std::runtime_error("token decode failed");
    }
    throw std::runtime_error("generation length exceeded");
}

int wmain(int argc, wchar_t ** argv) try {
    if (argc != 2 || _setmode(_fileno(stdin), _O_BINARY) < 0 || _setmode(_fileno(stdout), _O_BINARY) < 0) {
        throw std::runtime_error("expected GGUF path and binary pipes");
    }
    llama_backend_scope backend;
    ggml_backend_dev_t devices[] = {ggml_backend_dev_by_type(GGML_BACKEND_DEVICE_TYPE_GPU), nullptr};
    if (!devices[0] || strncmp(ggml_backend_dev_name(devices[0]), "CUDA", 4)) {
        throw std::runtime_error("CUDA device required");
    }
    auto params = llama_model_default_params();
    params.devices = devices;
    params.n_gpu_layers = 37;
    const auto path = std::filesystem::path(argv[1]).u8string();
    llama_model_ptr model(llama_model_load_from_file(path.c_str(), params));
    if (!model || llama_model_n_layer(model.get()) != 36) throw std::runtime_error("MOSS 8B required");
    const auto cfg = moss_delay_config_from_model(model.get());
    const int32_t vocab = llama_vocab_n_tokens(llama_model_get_vocab(model.get()));
    char arch[64] = {};
    llama_model_meta_val_str(model.get(), "general.architecture", arch, sizeof arch);
    if (strcmp(arch, "moss-tts-delay") || cfg.n_vq != 32 || cfg.audio_pad_code != 1024 ||
        cfg.audio_vocab_size != 1024 || vocab != 155648) throw std::runtime_error("incompatible GGUF");
    auto options = llama_context_default_params();
    options.n_ctx = 2048;
    options.n_batch = 1024;
    options.n_ubatch = 192;
    llama_context_ptr ctx(llama_init_from_model(model.get(), options));
    if (!ctx) throw std::runtime_error("CUDA context creation failed");
    send_line("READY");
    uint32_t header[3];
    while (const size_t count = fread(header, 1, sizeof header, stdin)) {
        if (count != sizeof header) throw std::runtime_error("incomplete request header");
        generate(ctx.get(), cfg, vocab, header[0], header[1], header[2]);
        send_line("AUDIO_READY");
    }
    return ferror(stdin) ? EXIT_FAILURE : EXIT_SUCCESS;
} catch (const std::exception & error) {
    fprintf(stderr, "MOSS: %s\n", error.what());
    return EXIT_FAILURE;
}
