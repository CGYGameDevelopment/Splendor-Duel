/*
 * The arithmetic of PolicyValueNet (packages/ai-trainer/src/ai_trainer/model.py)
 * for WebAssembly with 128-bit SIMD. Nothing else of the bot lives here.
 *
 * Built by scripts/build_wasm.py into network.wasm, and into network-plain.wasm
 * for browsers without relaxed SIMD. Both are committed, and give the same
 * numbers.
 *
 * Nearly all the time goes into multiplying vectors by weight matrices. Three
 * things make that quick:
 *
 *   panels    A matrix is stored in strips of 8 outputs, so one strip's results
 *             stay in registers. All positions of a batch go through a strip
 *             before the next one is touched, so the weights, which are far
 *             bigger than the caches, are read from memory once per batch.
 *   sparsity  Most inputs are zero: one-hot features and whatever a ReLU cut off.
 *             Each position lists its non-zero inputs once and skips the rest.
 *             Where few remain, the matrix is stored by input instead of in
 *             panels, so that what is needed of it lies together; see Sparse.
 *   bytes     The big matrices whose inputs are mostly not zero work on 8-bit
 *             integers, sixteen at a time; see Quantized.
 *
 * scripts/export_network.py also leaves out neurons that hardly ever fire, so the
 * inside of each block is narrower than in PyTorch.
 */

#include <stdint.h>
#include <wasm_simd128.h>

#define EXPORT(name) __attribute__((export_name(#name)))

/* Layout of observation.ts and actionSpace.ts; the model file repeats OBS_DIM as a check. */
enum {
  CARD_FEATURES = 37,
  CARD_SLOTS = 19,
  BUYABLE_SLOTS = 15,
  PYRAMID_SLOTS = 12,
  CARDS = 67,
  OBS_DIM = 1067,
  OBS_BOARD = CARD_SLOTS * CARD_FEATURES,
  CARD_DIM = 64,
  GROUPS = 6,
  POOLED = 2 * GROUPS * CARD_DIM,
  STEM_REST = OBS_DIM - OBS_BOARD,
  COLORS = 6, /* takeable: five gems and pearl */
  LINES = 145,
  MISC = 29,
  ACTIONS = 358,
  PANEL = 8,
  WIDE_PANEL = 32,
  LANES = PANEL / 4,
  MAX_DEPTH = 16,
};

static const int GROUP_START[GROUPS + 1] = {0, 5, 9, 12, 15, 18, 19};

/* -- Memory ---------------------------------------------------------------- */

extern unsigned char __heap_base;
static uintptr_t heap_top;

/* Allocations live as long as the module, so there is no free. */
static void *allocate(uintptr_t bytes) {
  uintptr_t at = (heap_top + 15) & ~(uintptr_t)15;
  heap_top = at + bytes;
  uintptr_t have = (uintptr_t)__builtin_wasm_memory_size(0) << 16;
  if (heap_top > have) {
    uintptr_t pages = (heap_top - have + 0xffff) >> 16;
    if (__builtin_wasm_memory_grow(0, pages) == (uintptr_t)-1) __builtin_trap();
  }
  return (void *)at;
}

static float *floats(int n) { return allocate((uintptr_t)n * sizeof(float)); }

/* -- Layers ---------------------------------------------------------------- */

typedef struct {
  int in, out;
  float *weight; /* panels of [in][PANEL] */
  float *bias;   /* padded to whole panels */
} Linear;

/* As Linear, for inputs that are nearly all zero. `out` is a multiple of PANEL. */
typedef struct {
  int in, out;
  float *weight; /* [in][out] */
  float *bias;
} Sparse;

/*
 * A matrix of 8-bit weights for inputs of 7 bits, 0 to 127. Output o is
 * step[o] * (the integer sum) + bias[o]. How inputs are brought into that range
 * is up to the caller; the exporter has folded undoing it into step and bias.
 */
typedef struct {
  int in, out;    /* in is a multiple of 4 */
  int8_t *weight; /* panels of [in / 4][WIDE_PANEL][4] */
  float *step, *bias;
} Quantized;

typedef struct {
  float *scale, *shift;
} Norm;

typedef struct {
  Norm norm; /* its output is in the 7-bit range of fc1 */
  Quantized fc1;
  Sparse fc2;
} Block;

static int width, depth, max_batch;
static Quantized stem_cards;
static float *stem_cards_scale;
static Sparse stem_rest;
static Linear card1, card2, line_worth, cell_position, cell_color, card_ctx, score1, score2,
    misc, value1, value2, belief;
static Norm out_norm;
static Block blocks[MAX_DEPTH];

static int padded(int n) { return (n + PANEL - 1) / PANEL * PANEL; }

static float *nonzero_value;
static int32_t *nonzero_at;
static int32_t *nonzero_count;

/*
 * y = x W^T + b for `rows` rows of `x`, `x_stride` apart. Rows of `y` are
 * padded(out) apart.
 */
static void linear(const Linear *l, const float *x, int x_stride, int rows, float *y) {
  const int in = l->in, y_stride = padded(l->out);
  for (int r = 0; r < rows; r++) {
    const float *row = x + r * x_stride;
    float *value = nonzero_value + r * in;
    int32_t *at = nonzero_at + r * in;
    int n = 0;
    for (int i = 0; i < in; i++) {
      value[n] = row[i];
      at[n] = i * PANEL;
      n += row[i] != 0;
    }
    nonzero_count[r] = n;
  }
  for (int p = 0; p < y_stride; p += PANEL) {
    const float *panel = l->weight + p * in;
    for (int r = 0; r < rows; r++) {
      const float *value = nonzero_value + r * in;
      const int32_t *at = nonzero_at + r * in;
      const int n = nonzero_count[r];
      v128_t sum[LANES];
      for (int k = 0; k < LANES; k++) sum[k] = wasm_v128_load(l->bias + p + 4 * k);
      int i = 0;
      for (; i + 4 <= n; i += 4) {
        const float *wa = panel + at[i], *wb = panel + at[i + 1];
        const float *wc = panel + at[i + 2], *wd = panel + at[i + 3];
        v128_t a = wasm_v128_load32_splat(value + i), b = wasm_v128_load32_splat(value + i + 1);
        v128_t c = wasm_v128_load32_splat(value + i + 2), d = wasm_v128_load32_splat(value + i + 3);
#pragma clang loop unroll(full)
        for (int k = 0; k < LANES; k++) {
          v128_t ab = wasm_f32x4_add(wasm_f32x4_mul(a, wasm_v128_load(wa + 4 * k)),
                                     wasm_f32x4_mul(b, wasm_v128_load(wb + 4 * k)));
          v128_t cd = wasm_f32x4_add(wasm_f32x4_mul(c, wasm_v128_load(wc + 4 * k)),
                                     wasm_f32x4_mul(d, wasm_v128_load(wd + 4 * k)));
          sum[k] = wasm_f32x4_add(sum[k], wasm_f32x4_add(ab, cd));
        }
      }
      for (; i < n; i++) {
        v128_t a = wasm_v128_load32_splat(value + i);
#pragma clang loop unroll(full)
        for (int k = 0; k < LANES; k++)
          sum[k] = wasm_f32x4_add(sum[k], wasm_f32x4_mul(a, wasm_v128_load(panel + at[i] + 4 * k)));
      }
      for (int k = 0; k < LANES; k++) wasm_v128_store(y + r * y_stride + p + 4 * k, sum[k]);
    }
  }
}

/* y += x W^T + b for rows of `x`, `x_stride` apart. */
static void sparse_onto(const Sparse *l, const float *x, int x_stride, int rows, float *y) {
  const int out = l->out;
  for (int r = 0; r < rows; r++, x += x_stride, y += out) {
    int n = 0;
    for (int i = 0; i < l->in; i++) {
      nonzero_at[n] = i;
      n += x[i] != 0;
    }
    for (int o = 0; o < out; o += 4)
      wasm_v128_store(y + o, wasm_f32x4_add(wasm_v128_load(y + o), wasm_v128_load(l->bias + o)));
    int k = 0;
    for (; k + 4 <= n; k += 4) {
      const int32_t *at = nonzero_at + k;
      const float *wa = l->weight + at[0] * out, *wb = l->weight + at[1] * out;
      const float *wc = l->weight + at[2] * out, *wd = l->weight + at[3] * out;
      const v128_t a = wasm_v128_load32_splat(x + at[0]), b = wasm_v128_load32_splat(x + at[1]);
      const v128_t c = wasm_v128_load32_splat(x + at[2]), d = wasm_v128_load32_splat(x + at[3]);
      for (int o = 0; o < out; o += 4) {
        v128_t ab = wasm_f32x4_add(wasm_f32x4_mul(a, wasm_v128_load(wa + o)),
                                   wasm_f32x4_mul(b, wasm_v128_load(wb + o)));
        v128_t cd = wasm_f32x4_add(wasm_f32x4_mul(c, wasm_v128_load(wc + o)),
                                   wasm_f32x4_mul(d, wasm_v128_load(wd + o)));
        wasm_v128_store(y + o, wasm_f32x4_add(wasm_v128_load(y + o), wasm_f32x4_add(ab, cd)));
      }
    }
    for (; k < n; k++) {
      const float *w = l->weight + nonzero_at[k] * out;
      const v128_t a = wasm_v128_load32_splat(x + nonzero_at[k]);
      for (int o = 0; o < out; o += 4)
        wasm_v128_store(y + o, wasm_f32x4_add(wasm_v128_load(y + o),
                                              wasm_f32x4_mul(a, wasm_v128_load(w + o))));
    }
  }
}

/* Rounds four vectors of floats to integers, limited to 0..127. */
static v128_t to_bytes(v128_t a, v128_t b, v128_t c, v128_t d) {
  const v128_t half = wasm_f32x4_splat(0.5f);
  a = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(a, half));
  b = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(b, half));
  c = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(c, half));
  d = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(d, half));
  const v128_t bytes =
      wasm_u8x16_narrow_i16x8(wasm_i16x8_narrow_i32x4(a, b), wasm_i16x8_narrow_i32x4(c, d));
  return wasm_u8x16_min(bytes, wasm_i8x16_splat(127));
}

/*
 * Adds to each 32-bit lane of `sum` the products of its four byte pairs. With
 * `x` in 0..127 the relaxed instruction has only one possible result.
 */
static v128_t add_products(v128_t sum, v128_t weight, v128_t x) {
#ifdef __wasm_relaxed_simd__
  return wasm_i32x4_relaxed_dot_i8x16_i7x16_add(weight, x, sum);
#else
  const v128_t low = wasm_i16x8_extmul_low_i8x16(weight, x);
  const v128_t high = wasm_i16x8_extmul_high_i8x16(weight, x);
  const v128_t pairs = wasm_i16x8_add(wasm_i16x8_shuffle(low, high, 0, 2, 4, 6, 8, 10, 12, 14),
                                      wasm_i16x8_shuffle(low, high, 1, 3, 5, 7, 9, 11, 13, 15));
  return wasm_i32x4_add(sum, wasm_i32x4_extadd_pairwise_i16x8(pairs));
#endif
}

/* As `linear`, for `x` in 0..127. Rows of `y` are `y_stride` apart. */
static void quantized(const Quantized *q, const uint8_t *x, int rows, float *y, int y_stride) {
  enum { VECTORS = WIDE_PANEL / 4 };
  const int in = q->in;
  for (int p = 0; p < q->out; p += WIDE_PANEL) {
    const int8_t *panel = q->weight + p * in;
    for (int r = 0; r < rows; r++) {
      const uint8_t *row = x + r * in;
      v128_t sum[VECTORS];
#pragma clang loop unroll(full)
      for (int k = 0; k < VECTORS; k++) sum[k] = wasm_i32x4_splat(0);
      for (int i = 0; i < in; i += 4) {
        const v128_t four = wasm_v128_load32_splat(row + i);
        const int8_t *weight = panel + i * WIDE_PANEL;
#pragma clang loop unroll(full)
        for (int k = 0; k < VECTORS; k++)
          sum[k] = add_products(sum[k], wasm_v128_load(weight + 16 * k), four);
      }
      for (int k = 0; k < VECTORS; k++) {
        const v128_t scaled =
            wasm_f32x4_mul(wasm_f32x4_convert_i32x4(sum[k]), wasm_v128_load(q->step + p + 4 * k));
        wasm_v128_store(y + r * y_stride + p + 4 * k,
                        wasm_f32x4_add(scaled, wasm_v128_load(q->bias + p + 4 * k)));
      }
    }
  }
}

static void relu(float *x, int n) {
  for (int i = 0; i < n; i++) x[i] = x[i] > 0 ? x[i] : 0;
}

/* LayerNorm over `width` values, as PyTorch computes it. */
static void normalize(const Norm *norm, const float *x, float *y) {
  v128_t total = wasm_f32x4_splat(0);
  for (int i = 0; i < width; i += 4) total = wasm_f32x4_add(total, wasm_v128_load(x + i));
  const float mean = (wasm_f32x4_extract_lane(total, 0) + wasm_f32x4_extract_lane(total, 1) +
                      wasm_f32x4_extract_lane(total, 2) + wasm_f32x4_extract_lane(total, 3)) /
                     width;
  const v128_t center = wasm_f32x4_splat(mean);
  v128_t squares = wasm_f32x4_splat(0);
  for (int i = 0; i < width; i += 4) {
    v128_t d = wasm_f32x4_sub(wasm_v128_load(x + i), center);
    squares = wasm_f32x4_add(squares, wasm_f32x4_mul(d, d));
  }
  const float variance =
      (wasm_f32x4_extract_lane(squares, 0) + wasm_f32x4_extract_lane(squares, 1) +
       wasm_f32x4_extract_lane(squares, 2) + wasm_f32x4_extract_lane(squares, 3)) /
      width;
  const v128_t inverse = wasm_f32x4_splat(1 / __builtin_sqrtf(variance + 1e-5f));
  for (int i = 0; i < width; i += 4) {
    v128_t d = wasm_f32x4_mul(wasm_f32x4_sub(wasm_v128_load(x + i), center), inverse);
    wasm_v128_store(y + i, wasm_f32x4_add(wasm_f32x4_mul(d, wasm_v128_load(norm->scale + i)),
                                          wasm_v128_load(norm->shift + i)));
  }
}

/* -- Loading ---------------------------------------------------------------- */

/*
 * Every tensor of the model file in order. `in` is 0 for a plain vector. In the
 * file a matrix is stored by output; `by_input` ones are turned when loaded.
 */
typedef struct {
  void *to;
  int in, out;
  int bytes; /* per number: 1 for integers, 2 and 4 for floats of that size */
  int by_input;
} Tensor;

static Tensor tensors[4 + 2 * 14 + 7 * MAX_DEPTH];
static int tensor_count;
static void *staging;

static void add_linear(Linear *l, int in, int out) {
  *l = (Linear){in, out, floats(in * padded(out)), floats(padded(out))};
  tensors[tensor_count++] = (Tensor){l->weight, in, out, 2, 0};
  tensors[tensor_count++] = (Tensor){l->bias, 0, out, 2, 0};
}

static void add_sparse(Sparse *l, int in, int out) {
  *l = (Sparse){in, out, floats(in * out), floats(out)};
  tensors[tensor_count++] = (Tensor){l->weight, in, out, 2, 1};
  tensors[tensor_count++] = (Tensor){l->bias, 0, out, 2, 0};
}

/* `out` is a whole number of wide panels; the exporter sees to it. */
static void add_quantized(Quantized *q, int in, int out) {
  if (in % 4 || out % WIDE_PANEL) __builtin_trap();
  *q = (Quantized){in, out, allocate((uintptr_t)in * out), floats(out), floats(out)};
  tensors[tensor_count++] = (Tensor){q->weight, in, out, 1, 0};
  tensors[tensor_count++] = (Tensor){q->step, 0, out, 4, 0};
  tensors[tensor_count++] = (Tensor){q->bias, 0, out, 4, 0};
}

static void add_norm(Norm *n) {
  *n = (Norm){floats(width), floats(width)};
  tensors[tensor_count++] = (Tensor){n->scale, 0, width, 4, 0};
  tensors[tensor_count++] = (Tensor){n->shift, 0, width, 4, 0};
}

static float from_half(uint16_t h) {
  const uint32_t sign = (uint32_t)(h & 0x8000) << 16, rest = h & 0x7fff;
  union { uint32_t bits; float value; } f;
  if (rest < 0x0400) { /* zero and subnormals */
    f.value = (float)rest * 0x1p-24f;
    f.bits |= sign;
  } else {
    f.bits = sign | ((rest << 13) + 0x38000000);
  }
  return f.value;
}

/* In bytes. */
EXPORT(tensor_size) int tensor_size(int i) {
  return tensors[i].out * (tensors[i].in ? tensors[i].in : 1) * tensors[i].bytes;
}

static float *obs, *logits, *values, *beliefs;
static int32_t *card_ids;
static float *cards_hidden, *cards, *stem_in, *hidden, *normed, *inner;
static float *out_worth, *out_position, *out_color, *out_ctx, *score_in, *score_hidden, *out_score,
    *out_misc, *value_hidden, *out_value, *out_belief;
static uint8_t *bytes_in;
static int32_t *score_slot;
static uint8_t line_cells[LINES][3];
static uint8_t line_length[LINES];

static void add_line(int *n, int length, int a, int b, int c) {
  line_length[*n] = (uint8_t)length;
  line_cells[*n][0] = (uint8_t)a;
  line_cells[*n][1] = (uint8_t)b;
  line_cells[*n][2] = (uint8_t)c;
  ++*n;
}

/* The order of VALID_LINES: by length, then by cells. */
static void build_lines(void) {
  static const int step_row[4] = {0, 1, 1, 1}, step_col[4] = {1, -1, 0, 1};
  int n = 0;
  for (int length = 1; length <= 3; length++)
    for (int cell = 0; cell < 25; cell++) {
      if (length == 1) {
        add_line(&n, 1, cell, 0, 0);
        continue;
      }
      for (int d = 0; d < 4; d++) {
        const int row = cell / 5 + (length - 1) * step_row[d];
        const int col = cell % 5 + (length - 1) * step_col[d];
        const int step = 5 * step_row[d] + step_col[d];
        if (row < 5 && col >= 0 && col < 5) add_line(&n, length, cell, cell + step, cell + 2 * step);
      }
    }
  if (n != LINES) __builtin_trap();
}

/* The width inside each block, to be filled in before init. */
static int32_t inner_width[MAX_DEPTH];
EXPORT(inner_width_at) int32_t *inner_width_at(void) { return inner_width; }

/* Allocates everything. Call once, then load_tensor for each tensor. */
EXPORT(init) void init(int width_, int depth_, int max_batch_) {
  if (width_ % WIDE_PANEL || depth_ > MAX_DEPTH) __builtin_trap();
  width = width_, depth = depth_, max_batch = max_batch_;
  heap_top = (uintptr_t)&__heap_base;
  tensor_count = 0;
  int widest = width;

  add_linear(&card1, CARD_FEATURES, CARD_DIM);
  add_linear(&card2, CARD_DIM, CARD_DIM);
  stem_cards_scale = floats(POOLED);
  tensors[tensor_count++] = (Tensor){stem_cards_scale, 0, POOLED, 4, 0};
  add_quantized(&stem_cards, POOLED, width);
  add_sparse(&stem_rest, STEM_REST, width);
  for (int i = 0; i < depth; i++) {
    add_norm(&blocks[i].norm);
    add_quantized(&blocks[i].fc1, width, inner_width[i]);
    add_sparse(&blocks[i].fc2, inner_width[i], width);
    if (inner_width[i] > widest) widest = inner_width[i];
  }
  add_norm(&out_norm);
  add_linear(&line_worth, width, COLORS + COLORS * COLORS + COLORS + 3);
  add_linear(&cell_position, width, 3 * 25);
  add_linear(&cell_color, width, 2 * COLORS);
  add_linear(&card_ctx, width, CARD_DIM);
  add_linear(&score1, 2 * CARD_DIM, 64);
  add_linear(&score2, 64, 2);
  add_linear(&misc, width, MISC);
  add_linear(&value1, width, 128);
  add_linear(&value2, 128, 1);
  add_linear(&belief, width, CARDS);

  const int b = max_batch;
  obs = floats(b * OBS_DIM);
  card_ids = allocate(b * CARD_SLOTS * sizeof(int32_t));
  logits = floats(b * ACTIONS);
  values = floats(b);
  beliefs = floats(b * CARDS);

  cards_hidden = floats(b * CARD_SLOTS * CARD_DIM);
  cards = floats(b * CARD_SLOTS * CARD_DIM);
  stem_in = floats(POOLED);
  bytes_in = allocate(b * (width > POOLED ? width : POOLED));
  hidden = floats(b * width);
  normed = floats(b * width);
  inner = floats(b * widest);
  out_worth = floats(b * padded(line_worth.out));
  out_position = floats(b * padded(cell_position.out));
  out_color = floats(b * padded(cell_color.out));
  out_ctx = floats(b * CARD_DIM);
  score_in = floats(b * BUYABLE_SLOTS * 2 * CARD_DIM);
  score_hidden = floats(b * BUYABLE_SLOTS * 64);
  out_score = floats(b * BUYABLE_SLOTS * padded(2));
  score_slot = allocate(b * BUYABLE_SLOTS * sizeof(int32_t));
  out_misc = floats(b * padded(MISC));
  value_hidden = floats(b * 128);
  out_value = floats(b * padded(1));
  out_belief = floats(b * padded(CARDS));

  /* The most rows x inputs any layer is given: the cards, or the widest layer. */
  int most = CARD_SLOTS * CARD_DIM;
  if (BUYABLE_SLOTS * 2 * CARD_DIM > most) most = BUYABLE_SLOTS * 2 * CARD_DIM;
  if (STEM_REST > most) most = STEM_REST;
  if (widest > most) most = widest;
  nonzero_value = floats(b * most);
  nonzero_at = allocate(b * most * sizeof(int32_t));
  nonzero_count = allocate(b * CARD_SLOTS * sizeof(int32_t));

  int largest = 0;
  for (int i = 0; i < tensor_count; i++) {
    if (tensor_size(i) > largest) largest = tensor_size(i);
  }
  staging = allocate(largest);
  build_lines();
}

EXPORT(obs_dim) int obs_dim(void) { return OBS_DIM; }
EXPORT(tensors_expected) int tensors_expected(void) { return tensor_count; }
EXPORT(staging_at) void *staging_at(void) { return staging; }

/* Unpacks tensor `i` from the staging area. */
EXPORT(load_tensor) void load_tensor(int i) {
  const Tensor t = tensors[i];
  if (t.bytes == 4) {
    __builtin_memcpy(t.to, staging, (unsigned long)tensor_size(i));
    return;
  }
  if (t.bytes == 1) {
    const int8_t *from = staging;
    for (int o = 0; o < t.out; o++) {
      int8_t *panel = (int8_t *)t.to + o / WIDE_PANEL * WIDE_PANEL * t.in;
      for (int k = 0; k < t.in; k++)
        panel[k / 4 * 4 * WIDE_PANEL + o % WIDE_PANEL * 4 + k % 4] = from[o * t.in + k];
    }
    return;
  }
  const uint16_t *from = staging;
  float *to = t.to;
  if (!t.in) {
    for (int o = 0; o < padded(t.out); o++) to[o] = o < t.out ? from_half(from[o]) : 0;
    return;
  }
  if (t.by_input) {
    for (int o = 0; o < t.out; o++)
      for (int k = 0; k < t.in; k++) to[k * t.out + o] = from_half(from[o * t.in + k]);
    return;
  }
  for (int o = 0; o < padded(t.out); o++) {
    float *panel = to + o / PANEL * PANEL * t.in;
    for (int k = 0; k < t.in; k++)
      panel[k * PANEL + o % PANEL] = o < t.out ? from_half(from[o * t.in + k]) : 0;
  }
}

EXPORT(obs_at) float *obs_at(void) { return obs; }
EXPORT(card_ids_at) int32_t *card_ids_at(void) { return card_ids; }
EXPORT(logits_at) float *logits_at(void) { return logits; }
EXPORT(values_at) float *values_at(void) { return values; }
EXPORT(beliefs_at) float *beliefs_at(void) { return beliefs; }

/* -- Forward pass ----------------------------------------------------------- */

/* The largest and mean value of each card feature within each group. */
static void pool_cards(const float *card, float *out) {
  for (int g = 0; g < GROUPS; g++) {
    const int from = GROUP_START[g], to = GROUP_START[g + 1];
    float *most = out + 2 * g * CARD_DIM, *mean = most + CARD_DIM;
    for (int f = 0; f < CARD_DIM; f++) {
      float top = card[from * CARD_DIM + f], total = top;
      for (int c = from + 1; c < to; c++) {
        const float x = card[c * CARD_DIM + f];
        top = x > top ? x : top;
        total += x;
      }
      most[f] = top;
      mean[f] = total / (to - from);
    }
  }
}

/* The colour on each board cell, COLORS for gold and empty ones. */
static void board_colors(const float *board, int *color) {
  for (int cell = 0; cell < 25; cell++) {
    color[cell] = COLORS;
    for (int c = 0; c < COLORS; c++)
      if (board[cell * 8 + c] != 0) color[cell] = c;
  }
}

/* What a line is worth: its colours, each pair of them, a triple, its length and its cells. */
static void line_logits(const int *color, const float *worth, const float *position, float *out) {
  const float *pair = worth + COLORS, *triple = pair + COLORS * COLORS, *length = triple + COLORS;
  for (int i = 0; i < LINES; i++) {
    const int n = line_length[i];
    float total = length[n - 1];
    int c[3];
    for (int k = 0; k < n; k++) {
      total += position[line_cells[i][k]];
      c[k] = color[line_cells[i][k]];
    }
    for (int k = 0; k < n; k++) {
      if (c[k] == COLORS) continue;
      total += worth[c[k]];
      for (int j = 0; j < n; j++)
        if (c[j] != COLORS) total += pair[c[k] * COLORS + c[j]];
    }
    if (n == 3 && c[0] == c[1] && c[1] == c[2] && c[0] != COLORS) total += triple[c[0]];
    out[i] = total;
  }
}

/*
 * Judges the first `n` positions written to obs and card_ids. Values are left
 * before their tanh. Beliefs are only worked out when asked for.
 */
EXPORT(evaluate) void evaluate(int n, int want_belief) {
  if (n > max_batch) __builtin_trap();
  for (int b = 0; b < n; b++)
    linear(&card1, obs + b * OBS_DIM, CARD_FEATURES, CARD_SLOTS,
           cards_hidden + b * CARD_SLOTS * CARD_DIM);
  relu(cards_hidden, n * CARD_SLOTS * CARD_DIM);
  linear(&card2, cards_hidden, CARD_DIM, n * CARD_SLOTS, cards);
  relu(cards, n * CARD_SLOTS * CARD_DIM);

  for (int b = 0; b < n; b++) {
    pool_cards(cards + b * CARD_SLOTS * CARD_DIM, stem_in);
    for (int i = 0; i < POOLED; i += 16) {
      v128_t part[4];
      for (int k = 0; k < 4; k++)
        part[k] = wasm_f32x4_mul(wasm_v128_load(stem_in + i + 4 * k),
                                 wasm_v128_load(stem_cards_scale + i + 4 * k));
      wasm_v128_store(bytes_in + b * POOLED + i, to_bytes(part[0], part[1], part[2], part[3]));
    }
  }
  quantized(&stem_cards, bytes_in, n, hidden, width);
  sparse_onto(&stem_rest, obs + OBS_BOARD, OBS_DIM, n, hidden);
  for (int d = 0; d < depth; d++) {
    for (int b = 0; b < n; b++) normalize(&blocks[d].norm, hidden + b * width, normed + b * width);
    for (int i = 0; i < n * width; i += 16)
      wasm_v128_store(bytes_in + i,
                      to_bytes(wasm_v128_load(normed + i), wasm_v128_load(normed + i + 4),
                               wasm_v128_load(normed + i + 8), wasm_v128_load(normed + i + 12)));
    const int narrow = blocks[d].fc1.out;
    quantized(&blocks[d].fc1, bytes_in, n, inner, narrow);
    relu(inner, n * narrow);
    sparse_onto(&blocks[d].fc2, inner, narrow, n, hidden);
  }
  for (int b = 0; b < n; b++) normalize(&out_norm, hidden + b * width, normed + b * width);
  relu(normed, n * width);

  linear(&line_worth, normed, width, n, out_worth);
  linear(&cell_position, normed, width, n, out_position);
  linear(&cell_color, normed, width, n, out_color);
  linear(&misc, normed, width, n, out_misc);
  linear(&value1, normed, width, n, value_hidden);
  relu(value_hidden, n * 128);
  linear(&value2, value_hidden, 128, n, out_value);
  linear(&card_ctx, normed, width, n, out_ctx);

  int scored = 0;
  for (int b = 0; b < n; b++)
    for (int slot = 0; slot < BUYABLE_SLOTS; slot++) {
      if (!card_ids[b * CARD_SLOTS + slot]) continue;
      float *in = score_in + scored * 2 * CARD_DIM;
      for (int f = 0; f < CARD_DIM; f++) {
        in[f] = cards[(b * CARD_SLOTS + slot) * CARD_DIM + f];
        in[CARD_DIM + f] = out_ctx[b * CARD_DIM + f];
      }
      score_slot[scored++] = b * CARD_SLOTS + slot;
    }
  linear(&score1, score_in, 2 * CARD_DIM, scored, score_hidden);
  relu(score_hidden, scored * 64);
  linear(&score2, score_hidden, 64, scored, out_score);

  /* Put each score at its action's index; see action_space.py. */
  for (int b = 0; b < n; b++) {
    float *out = logits + b * ACTIONS;
    const float *position = out_position + b * padded(cell_position.out);
    const float *by_color = out_color + b * padded(cell_color.out);
    const float *other = out_misc + b * padded(MISC);
    int color[25];
    board_colors(obs + b * OBS_DIM + OBS_BOARD, color);
    line_logits(color, out_worth + b * padded(line_worth.out), position, out);
    for (int i = LINES; i < LINES + 2 * CARDS; i++) out[i] = 0;
    for (int cell = 0; cell < 25; cell++) {
      const int c = color[cell];
      out[287 + cell] = position[25 + cell] + (c < COLORS ? by_color[c] : 0);
      out[322 + cell] = position[50 + cell] + (c < COLORS ? by_color[COLORS + c] : 0);
    }
    for (int i = 0; i < 8; i++) out[279 + i] = other[i];
    for (int i = 0; i < 10; i++) out[312 + i] = other[8 + i];
    for (int i = 0; i < 11; i++) out[347 + i] = other[18 + i];
    values[b] = out_value[b * padded(1)];
  }
  for (int i = 0; i < scored; i++) {
    const int b = score_slot[i] / CARD_SLOTS, slot = score_slot[i] % CARD_SLOTS;
    const int id = card_ids[score_slot[i]];
    logits[b * ACTIONS + LINES + id - 1] = out_score[i * padded(2)];
    if (slot < PYRAMID_SLOTS) logits[b * ACTIONS + LINES + CARDS + id - 1] = out_score[i * padded(2) + 1];
  }

  if (want_belief) {
    linear(&belief, normed, width, n, out_belief);
    for (int b = 0; b < n; b++)
      for (int i = 0; i < CARDS; i++) beliefs[b * CARDS + i] = out_belief[b * padded(CARDS) + i];
  }
}
