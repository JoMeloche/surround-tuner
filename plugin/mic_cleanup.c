/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Surround Tuner microphone cleanup, as a LADSPA plugin that PipeWire's
 * filter-chain loads. One mono voice channel at 48 kHz:
 *
 *   low cut -> RNNoise -> noise mix -> pause muting -> auto level -> gain -> limiter
 *
 * RNNoise also reports how likely each 10 ms frame is to be speech. Pause
 * muting and auto level both follow that, so neither reacts to a keyboard or
 * a fan the way a plain level-based gate or gain control does.
 */

#include "ladspa.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include <rnnoise.h>

#define RATE 48000
#define FRAME 480           /* RNNoise's frame, 10 ms */
#define DRY_DELAY 960       /* how far RNNoise's output lags its input */
#define SUB 32              /* limiter block and look-ahead */
#define SUBS (FRAME / SUB)
#define FRAMES_PER_S ((float)RATE / FRAME)

#define GATE_HOLD_FRAMES 30 /* keep word endings: 300 ms */
#define LEVEL_TARGET_DB -20.0f
#define LEVEL_MAX_UP_DB 20.0f
#define LEVEL_MAX_DOWN_DB -15.0f
#define LEVEL_VOICE 0.75f   /* how sure we must be that it is speech */
#define LEVEL_FLOOR_DB -52.0f
#define LEVEL_RANGE_DB 18.0f /* fainter than your voice by this: someone else */
#define CEILING 0.891f      /* -1 dBFS */

enum {
    P_IN, P_OUT, P_NOISE, P_GATE, P_AUTO, P_LOWCUT, P_GAIN, P_COUNT
};

typedef struct {
    const LADSPA_Data *port_in;
    LADSPA_Data *port_out;
    const LADSPA_Data *ctl[P_COUNT];

    DenoiseState *rnn;
    float in[FRAME], out[FRAME];
    int pos;

    float dry[DRY_DELAY];
    int dry_pos;

    /* low cut */
    float lc_hz, b0, b1, b2, a1, a2, z1, z2;

    float mix;              /* share of the untreated signal, smoothed */
    float gate;
    int hold;
    float level_db;         /* running loudness of the voice */
    int level_known;
    float auto_db;
    float gain;

    float lim_block[SUB];
    float lim_need;
    float lim_gain;
} Cleanup;

static float clampf(float v, float lo, float hi)
{
    if (!(v >= lo)) /* also catches NaN */
        return lo;
    return v > hi ? hi : v;
}

static float db_to_lin(float db) { return powf(10.0f, db / 20.0f); }

static void reset(Cleanup *c)
{
    memset(c->in, 0, sizeof(c->in));
    memset(c->out, 0, sizeof(c->out));
    memset(c->dry, 0, sizeof(c->dry));
    memset(c->lim_block, 0, sizeof(c->lim_block));
    c->pos = c->dry_pos = 0;
    c->lc_hz = -1.0f;
    c->z1 = c->z2 = 0.0f;
    c->mix = 0.0f;
    c->gate = 1.0f;
    c->hold = 0;
    c->level_known = 0;
    c->level_db = LEVEL_TARGET_DB;
    c->auto_db = 0.0f;
    c->gain = 1.0f;
    c->lim_need = c->lim_gain = 1.0f;
    rnnoise_init(c->rnn, NULL);
}

static LADSPA_Handle instantiate(const LADSPA_Descriptor *d, unsigned long rate)
{
    (void)d;
    if (rate != RATE) /* RNNoise is trained for 48 kHz only */
        return NULL;
    Cleanup *c = calloc(1, sizeof(*c));
    if (!c)
        return NULL;
    c->rnn = rnnoise_create(NULL);
    if (!c->rnn) {
        free(c);
        return NULL;
    }
    reset(c);
    return c;
}

static void connect_port(LADSPA_Handle h, unsigned long port, LADSPA_Data *data)
{
    Cleanup *c = h;
    if (port == P_IN)
        c->port_in = data;
    else if (port == P_OUT)
        c->port_out = data;
    else if (port < P_COUNT)
        c->ctl[port] = data;
}

static void activate(LADSPA_Handle h) { reset(h); }

static float control(const Cleanup *c, int port, float fallback)
{
    return c->ctl[port] ? *c->ctl[port] : fallback;
}

/* Second-order Butterworth high-pass; 0 Hz turns it off. */
static void set_low_cut(Cleanup *c, float hz)
{
    if (hz == c->lc_hz)
        return;
    c->lc_hz = hz;
    if (hz < 10.0f) {
        c->b0 = 1.0f;
        c->b1 = c->b2 = c->a1 = c->a2 = 0.0f;
        return;
    }
    float w = 2.0f * (float)M_PI * hz / RATE;
    float cw = cosf(w), alpha = sinf(w) / (2.0f * (float)M_SQRT1_2);
    float a0 = 1.0f + alpha;
    c->b0 = c->b2 = (1.0f + cw) / 2.0f / a0;
    c->b1 = -(1.0f + cw) / a0;
    c->a1 = -2.0f * cw / a0;
    c->a2 = (1.0f - alpha) / a0;
}

static void update_auto_level(Cleanup *c, float voice, float rms_db, int on)
{
    float want = 0.0f;
    if (on) {
        float floor_db = c->level_known ? fmaxf(LEVEL_FLOOR_DB, c->level_db - LEVEL_RANGE_DB)
                                        : LEVEL_FLOOR_DB;
        if (voice > LEVEL_VOICE && rms_db > floor_db) {
            /* Start from the first voiced frame, then average over ~1 s. */
            float k = c->level_known ? 1.0f / FRAMES_PER_S : 1.0f;
            c->level_db += k * (rms_db - c->level_db);
            c->level_known = 1;
        } else {
            return; /* hold the gain through pauses */
        }
        want = clampf(LEVEL_TARGET_DB - c->level_db, LEVEL_MAX_DOWN_DB, LEVEL_MAX_UP_DB);
    } else {
        c->level_known = 0;
    }
    float up = 8.0f / FRAMES_PER_S, down = 20.0f / FRAMES_PER_S; /* dB per frame */
    c->auto_db += clampf(want - c->auto_db, -down, up);
}

/* Limit one block to CEILING without clipping. The gain is interpolated
 * between block edges, and each edge is safe for the blocks on both sides, so
 * every sample stays under the ceiling. Delays the signal by one block. */
static void limit_block(Cleanup *c, float *x)
{
    float peak = 0.0f;
    for (int i = 0; i < SUB; i++)
        peak = fmaxf(peak, fabsf(x[i]));
    float need = peak > CEILING ? CEILING / peak : 1.0f;
    float released = c->lim_gain + (1.0f - c->lim_gain) * 0.008f; /* ~80 ms */
    float end = fminf(released, fminf(need, c->lim_need));
    float step = (end - c->lim_gain) / SUB;
    for (int i = 0; i < SUB; i++) {
        float y = c->lim_block[i] * (c->lim_gain + step * (i + 1));
        c->lim_block[i] = x[i];
        x[i] = clampf(y, -1.0f, 1.0f);
    }
    c->lim_gain = end;
    c->lim_need = need;
}

static void process_frame(Cleanup *c)
{
    float strength = clampf(control(c, P_NOISE, 1.0f), 0.0f, 1.0f);
    float threshold = clampf(control(c, P_GATE, 0.0f), 0.0f, 0.99f);
    int auto_on = control(c, P_AUTO, 0.0f) >= 0.5f;
    float user_db = clampf(control(c, P_GAIN, 0.0f), -24.0f, 24.0f);
    float x[FRAME], y[FRAME];

    set_low_cut(c, clampf(control(c, P_LOWCUT, 0.0f), 0.0f, 400.0f));
    for (int i = 0; i < FRAME; i++) {
        float s = isfinite(c->in[i]) ? c->in[i] : 0.0f;
        float v = c->b0 * s + c->z1;
        c->z1 = c->b1 * s - c->a1 * v + c->z2 + 1e-20f;
        c->z2 = c->b2 * s - c->a2 * v;
        x[i] = v * 32768.0f; /* RNNoise works on 16-bit scale */
    }
    float voice = rnnoise_process_frame(c->rnn, y, x);

    /* Strength is how far noise may be turned down: 0 to 40 dB, then fully
     * removed. Leaving a little noise in sounds more natural. */
    float mix = strength >= 0.995f ? 0.0f : db_to_lin(-40.0f * strength);
    float mix_step = (mix - c->mix) / FRAME;
    float energy = 0.0f;
    for (int i = 0; i < FRAME; i++) {
        float dry = c->dry[c->dry_pos];
        c->dry[c->dry_pos] = x[i];
        c->dry_pos = (c->dry_pos + 1) % DRY_DELAY;
        c->mix += mix_step;
        y[i] = (y[i] + (dry - y[i]) * c->mix) / 32768.0f;
        energy += y[i] * y[i];
    }
    c->mix = mix;

    if (threshold <= 0.0f || voice >= threshold)
        c->hold = GATE_HOLD_FRAMES;
    else if (c->hold > 0)
        c->hold--;
    float gate_to = c->hold > 0 ? 1.0f : 0.0f;
    float gate_end = gate_to > c->gate ? 1.0f : fmaxf(gate_to, c->gate - 0.1f);

    /* Not log10f: it got a new symbol version in glibc 2.43, and this plugin is
     * built against the Flatpak's glibc but loaded on hosts with older ones. */
    float rms_db = (float)(10.0 * log10(energy / FRAME + 1e-12));
    update_auto_level(c, voice, rms_db, auto_on);
    float gain = db_to_lin(user_db + c->auto_db);

    float g0 = c->gate * c->gain, dg = (gate_end * gain - g0) / FRAME;
    for (int i = 0; i < FRAME; i++)
        y[i] *= g0 + dg * (i + 1);
    c->gate = gate_end;
    c->gain = gain;

    for (int b = 0; b < SUBS; b++)
        limit_block(c, y + b * SUB);
    memcpy(c->out, y, sizeof(y));
}

static void run(LADSPA_Handle h, unsigned long n)
{
    Cleanup *c = h;
    for (unsigned long i = 0; i < n; i++) {
        float s = c->port_in[i]; /* in and out may be the same buffer */
        c->port_out[i] = c->out[c->pos];
        c->in[c->pos] = s;
        if (++c->pos == FRAME) {
            c->pos = 0;
            process_frame(c);
        }
    }
}

static void cleanup(LADSPA_Handle h)
{
    Cleanup *c = h;
    rnnoise_destroy(c->rnn);
    free(c);
}

#define CONTROL (LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL)
#define RANGE (LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE)

static const LADSPA_PortDescriptor port_descriptors[P_COUNT] = {
    [P_IN] = LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO,
    [P_OUT] = LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO,
    [P_NOISE] = CONTROL, [P_GATE] = CONTROL, [P_AUTO] = CONTROL,
    [P_LOWCUT] = CONTROL, [P_GAIN] = CONTROL,
};

static const char *const port_names[P_COUNT] = {
    [P_IN] = "Input", [P_OUT] = "Output",
    [P_NOISE] = "Noise removal", [P_GATE] = "Voice threshold",
    [P_AUTO] = "Auto level", [P_LOWCUT] = "Low cut", [P_GAIN] = "Gain",
};

static const LADSPA_PortRangeHint port_hints[P_COUNT] = {
    [P_NOISE] = {RANGE | LADSPA_HINT_DEFAULT_MAXIMUM, 0.0f, 1.0f},
    [P_GATE] = {RANGE | LADSPA_HINT_DEFAULT_MINIMUM, 0.0f, 0.99f},
    [P_AUTO] = {LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0.0f, 1.0f},
    [P_LOWCUT] = {RANGE | LADSPA_HINT_DEFAULT_MINIMUM, 0.0f, 400.0f},
    [P_GAIN] = {RANGE | LADSPA_HINT_DEFAULT_0, -24.0f, 24.0f},
};

static const LADSPA_Descriptor descriptor = {
    .UniqueID = 0x5354, /* only used by hosts that look plugins up by number */
    .Label = "mic_cleanup",
    .Properties = LADSPA_PROPERTY_HARD_RT_CAPABLE,
    .Name = "Surround Tuner microphone cleanup",
    .Maker = "Surround Tuner contributors",
    .Copyright = "GPL-3.0-or-later",
    .PortCount = P_COUNT,
    .PortDescriptors = port_descriptors,
    .PortNames = port_names,
    .PortRangeHints = port_hints,
    .instantiate = instantiate,
    .connect_port = connect_port,
    .activate = activate,
    .run = run,
    .cleanup = cleanup,
};

__attribute__((visibility("default")))
const LADSPA_Descriptor *ladspa_descriptor(unsigned long index)
{
    return index == 0 ? &descriptor : NULL;
}
