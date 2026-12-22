/* Surround Tuner dynamics: volume leveling, footstep boost, dialogue boost,
 * night mode and a safety limiter for 7.1 sound, as one LADSPA plugin.
 *
 * It is loaded by the PipeWire that runs on the user's system, which may be
 * older than the toolchain it was built with, so it must not depend on a
 * recent C library: only calloc and free are used, and the maths is local.
 *
 * Sound is processed in short hops (32 samples at 48 kHz). Every detector is
 * shared by all channels it acts on, so the sound image never shifts. With
 * all features off the output is the input, bit for bit, LATENCY_HOPS later.
 *
 * License: GPL-3.0-or-later
 */

#include <stdlib.h>

#include "ladspa_min.h"

#define CH 8
enum { FL, FR, FC, LFE, RL, RR, SL, SR };

enum {
    C_BYPASS,       /* 1 = pass through, for test noise */
    C_LEVEL_ON,     /* 0/1 */
    C_LEVEL_TARGET, /* LUFS */
    C_LEVEL_BOOST,  /* most it may turn up, dB */
    C_FOOTSTEPS,    /* 0..1 */
    C_DIALOGUE,     /* 0..1 */
    C_NIGHT_ON,     /* 0/1 */
    C_NIGHT,        /* strength 0..1 */
    C_NIGHT_BASS,   /* bass reduction, dB */
    N_CONTROLS
};
#define N_PORTS (2 * CH + N_CONTROLS)

#define BASE_HOP 32
#define MAX_HOP 256
#define LOOKAHEAD 3 /* limiter lookahead, in hops */
#define CEILING 0.966f /* -0.3 dBFS */
#define FLOOR_P 1e-12f /* -120 dB, as power */

/* ---- small maths ------------------------------------------------------ */

typedef union { float f; unsigned int i; } fbits;

static inline float clampf(float x, float lo, float hi) { return x < lo ? lo : x > hi ? hi : x; }
static inline float maxf(float a, float b) { return a > b ? a : b; }
static inline float minf(float a, float b) { return a < b ? a : b; }
static inline float absf(float x) { return x < 0 ? -x : x; }

static float smoothstep(float lo, float hi, float x)
{
    float t = clampf((x - lo) / (hi - lo), 0.f, 1.f);
    return t * t * (3.f - 2.f * t);
}

/* log2 of a positive number, within 0.0001. */
static float log2_fast(float x)
{
    fbits u;
    float m, t, t2;
    int e;
    u.f = x;
    e = (int)(u.i >> 23) - 127;
    u.i = (u.i & 0x007fffffu) | 0x3f800000u;
    m = u.f;
    if (m > 1.41421356f) { m *= 0.5f; e++; }
    t = (m - 1.f) / (m + 1.f);
    t2 = t * t;
    return (float)e + t * (2.88539f + t2 * (0.961797f + t2 * (0.577078f + t2 * 0.412199f)));
}

static float exp2_fast(float x)
{
    fbits u;
    float f, y;
    int e;
    x = clampf(x, -120.f, 120.f);
    e = (int)x;
    if ((float)e > x) e--;
    f = (x - (float)e) * 0.693147181f;
    y = 1.f + f * (1.f + f * (0.5f + f * (0.166666667f + f * (0.0416666667f + f * (0.00833333f + f * 0.00138889f)))));
    u.i = (unsigned int)(e + 127) << 23;
    return y * u.f;
}

static inline float power_db(float p) { return 3.01029996f * log2_fast(p + FLOOR_P); }
static inline float db_gain(float db) { return db == 0.f ? 1.f : exp2_fast(db * 0.166096405f); }

/* Sine and cosine for filter design, 0 <= x <= pi/2. */
static void sincos_small(double x, double *s, double *c)
{
    double x2 = x * x, ts = x, tc = 1.0, ss = x, cc = 1.0;
    int k;
    for (k = 1; k < 12; k++) {
        tc *= -x2 / ((2 * k - 1) * (2 * k));
        ts *= -x2 / ((2 * k) * (2 * k + 1));
        cc += tc;
        ss += ts;
    }
    *s = ss;
    *c = cc;
}

/* ---- filters ---------------------------------------------------------- */

typedef struct { float b0, b1, b2, a1, a2; } Biquad;
typedef struct { float z1, z2; } State;

static inline float run_bq(const Biquad *q, State *s, float x)
{
    float y = q->b0 * x + s->z1;
    s->z1 = q->b1 * x - q->a1 * y + s->z2;
    s->z2 = q->b2 * x - q->a2 * y;
    return y;
}

static void design(double rate, double freq, double q, double *s, double *c, double *alpha)
{
    double w = 3.14159265358979 * 2.0 * freq / rate;
    if (w > 1.55) w = 1.55; /* far below Nyquist at every rate we meet */
    sincos_small(w, s, c);
    *alpha = *s / (2.0 * q);
}

/* Band-pass with 0 dB in the middle. */
static Biquad bandpass(double rate, double freq, double q)
{
    double s, c, al;
    Biquad b;
    design(rate, freq, q, &s, &c, &al);
    b.b0 = (float)(al / (1 + al));
    b.b1 = 0.f;
    b.b2 = -b.b0;
    b.a1 = (float)(-2 * c / (1 + al));
    b.a2 = (float)((1 - al) / (1 + al));
    return b;
}

static Biquad highpass(double rate, double freq, double q)
{
    double s, c, al;
    Biquad b;
    design(rate, freq, q, &s, &c, &al);
    b.b0 = (float)((1 + c) / 2 / (1 + al));
    b.b1 = -2.f * b.b0;
    b.b2 = b.b0;
    b.a1 = (float)(-2 * c / (1 + al));
    b.a2 = (float)((1 - al) / (1 + al));
    return b;
}

/* The +4 dB high shelf of the BS.1770 loudness weighting. */
static Biquad kshelf(double rate)
{
    const double A = 1.2589254, sqA = 1.1220185; /* 10^(4/40), its root */
    double s, c, al, a0;
    Biquad b;
    design(rate, 1681.97, 0.7071752, &s, &c, &al);
    a0 = (A + 1) - (A - 1) * c + 2 * sqA * al;
    b.b0 = (float)(A * ((A + 1) + (A - 1) * c + 2 * sqA * al) / a0);
    b.b1 = (float)(-2 * A * ((A - 1) + (A + 1) * c) / a0);
    b.b2 = (float)(A * ((A + 1) + (A - 1) * c - 2 * sqA * al) / a0);
    b.a1 = (float)(2 * ((A - 1) - (A + 1) * c) / a0);
    b.a2 = (float)(((A + 1) - (A - 1) * c - 2 * sqA * al) / a0);
    return b;
}

/* ---- plugin state ----------------------------------------------------- */

typedef struct {
    const LADSPA_Data *port[N_PORTS];
    double rate;
    int hop;
    float hop_s; /* seconds per hop */

    /* filters */
    Biquad k1, k2, step_lo, step_hi, speech, presence;
    State k1_s[CH], k2_s[CH], lo_s[CH], hi_s[CH], sp_s[CH], pr_s, mid_s;
    float lp_bass[CH], lp_rumble[CH];
    float c_bass, c_rumble;

    /* smoothed settings: 0 = the feature is out of the signal path */
    float level_mix, target, max_boost, steps, dialogue, night_mix, night, night_bass;
    int warm; /* settings have been read once */

    /* detectors, as power or dB */
    float instant, momentary, loudness, silent_s, fresh_s, level_db;
    int have_loudness;
    float step_db;
    float speech_act, phantom, mid_p, side_p;
    float night_bed, night_centre;

    /* gains at the end of the last hop; each hop ramps from these */
    float g_level, g_step, g_step_all, g_rumble;
    float g_centre, g_presence, g_duck, g_mid;
    float g_nbed, g_ncentre, g_nbass;

    /* limiter */
    float need[LOOKAHEAD + 1]; /* gain each queued hop needs, oldest first */
    float g_lim;

    float in[CH][MAX_HOP];
    float out[CH][MAX_HOP];
    float queue[LOOKAHEAD][CH][MAX_HOP];
    int qpos, fill;
} Dsp;

/* Filters ringing out into silence reach denormal numbers, which are slow. */
static void flush_states(Dsp *d)
{
    State *groups[] = {d->k1_s, d->k2_s, d->lo_s, d->hi_s, d->sp_s};
    unsigned g;
    int c;
    for (g = 0; g < sizeof(groups) / sizeof(groups[0]); g++)
        for (c = 0; c < CH; c++) {
            State *s = &groups[g][c];
            if (absf(s->z1) + absf(s->z2) < 1e-15f) s->z1 = s->z2 = 0.f;
        }
    if (absf(d->pr_s.z1) + absf(d->pr_s.z2) < 1e-15f) d->pr_s.z1 = d->pr_s.z2 = 0.f;
    if (absf(d->mid_s.z1) + absf(d->mid_s.z2) < 1e-15f) d->mid_s.z1 = d->mid_s.z2 = 0.f;
    for (c = 0; c < CH; c++) {
        if (absf(d->lp_bass[c]) < 1e-15f) d->lp_bass[c] = 0.f;
        if (absf(d->lp_rumble[c]) < 1e-15f) d->lp_rumble[c] = 0.f;
    }
}

/* One-pole smoothing factor per hop for a time constant in seconds. */
static inline float per_hop(const Dsp *d, float tau) { return 1.f - exp2_fast(-1.442695f * d->hop_s / tau); }

static inline float approach(float cur, float to, float k)
{
    float next = cur + (to - cur) * k;
    return absf(next - to) < 1e-4f ? to : next;
}

static float follow(const Dsp *d, float cur, float to, float attack, float release)
{
    return cur + (to - cur) * per_hop(d, to > cur ? attack : release);
}

static void reset_state(Dsp *d)
{
    int c, i, h;
    State zero = {0.f, 0.f};
    for (c = 0; c < CH; c++) {
        d->k1_s[c] = d->k2_s[c] = d->lo_s[c] = d->hi_s[c] = d->sp_s[c] = zero;
        d->lp_bass[c] = d->lp_rumble[c] = 0.f;
        for (i = 0; i < MAX_HOP; i++) {
            d->in[c][i] = d->out[c][i] = 0.f;
            for (h = 0; h < LOOKAHEAD; h++) d->queue[h][c][i] = 0.f;
        }
    }
    d->pr_s = d->mid_s = zero;
    for (h = 0; h <= LOOKAHEAD; h++) d->need[h] = 1.f;
    d->g_lim = 1.f;
    d->qpos = d->fill = 0;
    d->instant = d->momentary = d->mid_p = d->side_p = 0.f;
    d->silent_s = 10.f;
    d->step_db = d->night_bed = d->night_centre = -120.f;
    d->speech_act = d->phantom = 0.f;
}

/* ---- settings --------------------------------------------------------- */

static float control(const Dsp *d, int i, float lo, float hi)
{
    const LADSPA_Data *p = d->port[2 * CH + i];
    float v = p ? *p : 0.f;
    if (!(v == v)) v = lo;
    return clampf(v, lo, hi);
}

static void read_settings(Dsp *d)
{
    float on = control(d, C_BYPASS, 0, 1) > 0.5f ? 0.f : 1.f;
    float k = d->warm ? per_hop(d, 0.06f) : 1.f;
    d->level_mix = approach(d->level_mix, on * (control(d, C_LEVEL_ON, 0, 1) > 0.5f), k);
    d->target = approach(d->target, control(d, C_LEVEL_TARGET, -40, -10), k);
    d->max_boost = approach(d->max_boost, control(d, C_LEVEL_BOOST, 0, 20), k);
    d->steps = approach(d->steps, on * control(d, C_FOOTSTEPS, 0, 1), k);
    d->dialogue = approach(d->dialogue, on * control(d, C_DIALOGUE, 0, 1), k);
    d->night_mix = approach(d->night_mix, on * (control(d, C_NIGHT_ON, 0, 1) > 0.5f), k);
    d->night = approach(d->night, control(d, C_NIGHT, 0, 1), k);
    d->night_bass = approach(d->night_bass, control(d, C_NIGHT_BASS, 0, 24), k);
    d->warm = 1;
}

/* ---- one hop ---------------------------------------------------------- */

/* Night mode's curve: level in, gain out, both in dB. Mirrored by
 * surround_tuner/dsp/dynamics.py, which draws it. */
static float night_curve(float level, float s)
{
    const float pivot = -26.f, knee = 5.f;
    float over = level - pivot, down = 0.35f + 0.45f * s, up = 0.2f + 0.35f * s, most = 4.f + 8.f * s;
    float g;
    if (over >= knee) g = -over * down;
    else if (over <= -knee) g = -over * up;
    else { /* parabola joining both slopes */
        float t = (over + knee) / (2.f * knee);
        g = knee * up * (1.f - t) * (1.f - t) - knee * down * t * t;
    }
    if (g > most) g = most;
    if (g > 0.f) g *= smoothstep(-72.f, -54.f, level); /* leave hiss alone */
    return g;
}

static void update_loudness(Dsp *d, float power)
{
    /* Loudness as in BS.1770, but running: slow to turn up, so quiet scenes
     * stay quiet, quicker to turn down, and quick after a pause, when
     * something else has probably started. */
    float m, s, tau;
    d->instant += (power - d->instant) * per_hop(d, 0.04f);
    if (power_db(d->instant) < -60.f) {
        d->silent_s = minf(d->silent_s + d->hop_s, 10.f);
        return; /* hold the gain through silence */
    }
    if (d->silent_s > 1.5f) {
        d->fresh_s = 3.f;
        d->momentary = d->instant;
    }
    d->momentary += (power - d->momentary) * per_hop(d, 0.3f);
    m = -0.691f + power_db(d->momentary);
    d->silent_s = 0.f;
    if (!d->have_loudness) {
        d->loudness = m;
        d->have_loudness = 1;
        return;
    }
    s = d->loudness;
    if (d->fresh_s > 0.f) {
        d->fresh_s -= d->hop_s;
        tau = 0.7f;
    } else if (m > s + 8.f) tau = 0.8f;
    else if (m > s) tau = 3.f;
    else if (m > s - 12.f) tau = 10.f;
    else tau = 25.f;
    d->loudness = s + (m - s) * per_hop(d, tau);
}

static void process_hop(Dsp *d)
{
    const int n = d->hop;
    const float inv = 1.f / (float)n;
    float p_all = 0.f, p_step = 0.f, p_bed = 0.f, p_centre = 0.f, p_mid = 0.f, p_side = 0.f;
    float p_sp_centre = 0.f, p_sp_bed = 0.f, peak = 0.f;
    float lo[CH][MAX_HOP], hi[CH][MAX_HOP];
    float (*x)[MAX_HOP] = d->in;
    float (*q)[MAX_HOP] = d->queue[d->qpos];
    float to, need, g0, g1;
    int c, i, active;

    read_settings(d);
    active = d->level_mix > 0.f || d->steps > 0.f || d->dialogue > 0.f || d->night_mix > 0.f;

    /* 1. Volume leveling. The detector always runs, so switching it on
     *    starts from the right gain. */
    for (c = 0; c < CH; c++) {
        float p = 0.f;
        if (c == LFE) continue;
        for (i = 0; i < n; i++) {
            float y = run_bq(&d->k2, &d->k2_s[c], run_bq(&d->k1, &d->k1_s[c], x[c][i]));
            p += y * y;
        }
        p_all += p * (c >= RL ? 1.41f : 1.f);
    }
    update_loudness(d, p_all * inv);
    to = d->have_loudness ? clampf(d->target - d->loudness, -24.f, d->max_boost) : 0.f;
    d->level_db += (to - d->level_db) * per_hop(d, 0.25f);
    g0 = d->g_level;
    g1 = db_gain(d->level_db * d->level_mix);
    if (d->level_mix == 0.f) g1 = 1.f;
    d->g_level = g1;
    for (c = 0; c < CH; c++)
        for (i = 0; i < n; i++) x[c][i] *= g0 + (g1 - g0) * (i + 1) * inv;

    /* 2. Footsteps: lift quiet detail in the bands steps live in, keep loud
     *    shots from masking it, and thin out the rumble below. */
    for (c = 0; c < CH; c++) {
        float p = 0.f;
        if (c == LFE) continue;
        for (i = 0; i < n; i++) {
            float l = run_bq(&d->step_lo, &d->lo_s[c], x[c][i]);
            float h = run_bq(&d->step_hi, &d->hi_s[c], x[c][i]);
            lo[c][i] = l;
            hi[c][i] = h;
            p += h * h + 0.35f * l * l;
        }
        p_step = maxf(p_step, p);
    }
    d->step_db = follow(d, d->step_db, power_db(p_step * inv), 0.002f, 0.12f);
    {
        float quiet = smoothstep(-82.f, -68.f, d->step_db) * (1.f - smoothstep(-42.f, -24.f, d->step_db));
        float loud = smoothstep(-26.f, -12.f, d->step_db);
        float s0 = d->g_step, a0 = d->g_step_all, r0 = d->g_rumble;
        float s1 = db_gain(11.f * d->steps * quiet) - 1.f;
        float a1 = db_gain(-5.f * d->steps * loud);
        float r1 = db_gain(-6.f * d->steps);
        for (c = 0; c < CH; c++) {
            for (i = 0; i < n; i++) {
                float t = (i + 1) * inv, r = r0 + (r1 - r0) * t, y = x[c][i];
                d->lp_rumble[c] += (y - d->lp_rumble[c]) * d->c_rumble;
                if (c == LFE) y *= r;
                else y += (s0 + (s1 - s0) * t) * (hi[c][i] + 0.6f * lo[c][i]) - (1.f - r) * d->lp_rumble[c];
                x[c][i] = y * (a0 + (a1 - a0) * t);
            }
        }
        d->g_step = s1;
        d->g_step_all = a1;
        d->g_rumble = r1;
    }

    /* 3. Dialogue: raise and brighten the centre, and duck the rest while
     *    someone speaks. Without a centre signal, lift the voice band of
     *    what left and right share instead. */
    for (c = 0; c < CH; c++) {
        float p = 0.f;
        if (c == LFE) continue;
        for (i = 0; i < n; i++) {
            float y = run_bq(&d->speech, &d->sp_s[c], x[c][i]);
            p += y * y;
        }
        if (c == FC) p_sp_centre = p; else p_sp_bed += p;
    }
    for (i = 0; i < n; i++) {
        float m = 0.5f * (x[FL][i] + x[FR][i]), s = 0.5f * (x[FL][i] - x[FR][i]);
        p_mid += m * m;
        p_side += s * s;
    }
    {
        float cdb = power_db(p_sp_centre * inv), bdb = power_db(p_sp_bed * inv);
        float speaking = smoothstep(-60.f, -48.f, cdb) * smoothstep(-16.f, -6.f, cdb - bdb);
        float shared;
        float no_centre = smoothstep(14.f, 24.f, power_db(p_mid * inv) - cdb);
        float c0 = d->g_centre, p0 = d->g_presence, d0 = d->g_duck, m0 = d->g_mid, c1, p1, d1, m1;
        d->mid_p += (p_mid - d->mid_p) * per_hop(d, 0.15f);
        d->side_p += (p_side - d->side_p) * per_hop(d, 0.15f);
        shared = d->mid_p > 1e-9f ? clampf(1.f - 1.5f * d->side_p / d->mid_p, 0.f, 1.f) : 0.f;
        d->speech_act = follow(d, d->speech_act, speaking, 0.05f, 0.7f);
        d->phantom = follow(d, d->phantom, shared * no_centre, 0.08f, 0.4f);
        c1 = db_gain(6.f * d->dialogue);
        p1 = db_gain(4.f * d->dialogue) - 1.f;
        d1 = db_gain(-6.f * d->dialogue * d->speech_act);
        m1 = (db_gain(8.f * d->dialogue) - 1.f) * d->phantom;
        for (i = 0; i < n; i++) {
            float t = (i + 1) * inv, y = x[FC][i], v, m, duck = d0 + (d1 - d0) * t;
            v = run_bq(&d->presence, &d->pr_s, y);
            x[FC][i] = (y + (p0 + (p1 - p0) * t) * v) * (c0 + (c1 - c0) * t);
            m = run_bq(&d->speech, &d->mid_s, 0.5f * (x[FL][i] + x[FR][i])) * (m0 + (m1 - m0) * t);
            x[FL][i] += m;
            x[FR][i] += m;
            for (c = 0; c < CH; c++)
                if (c != FC) x[c][i] *= duck;
        }
        d->g_centre = c1;
        d->g_presence = p1;
        d->g_duck = d1;
        d->g_mid = m1;
    }

    /* 4. Night mode. The centre has its own detector, so an explosion around
     *    you does not push voices down with it. */
    for (c = 0; c < CH; c++) {
        float p = 0.f;
        for (i = 0; i < n; i++) p += x[c][i] * x[c][i];
        if (c == FC) p_centre = p; else p_bed += c == LFE ? 0.5f * p : p;
    }
    {
        float b = power_db(p_bed * inv), v = power_db(p_centre * inv), gb, gc;
        float b0 = d->g_nbed, v0 = d->g_ncentre, s0 = d->g_nbass, b1, v1, s1;
        d->night_bed = follow(d, d->night_bed, maxf(b, v - 10.f), 0.004f, 0.45f);
        d->night_centre = follow(d, d->night_centre, maxf(v, b - 18.f), 0.004f, 0.45f);
        gb = night_curve(d->night_bed, d->night);
        gc = night_curve(d->night_centre, d->night);
        b1 = db_gain(gb * d->night_mix);
        v1 = db_gain(gc * d->night_mix);
        s1 = db_gain(-d->night_bass * d->night_mix);
        for (c = 0; c < CH; c++) {
            float a0 = c == FC ? v0 : b0, a1 = c == FC ? v1 : b1;
            for (i = 0; i < n; i++) {
                float t = (i + 1) * inv, s = s0 + (s1 - s0) * t, y = x[c][i];
                d->lp_bass[c] += (y - d->lp_bass[c]) * d->c_bass;
                if (c == LFE) y *= s; else y -= (1.f - s) * d->lp_bass[c];
                x[c][i] = y * (a0 + (a1 - a0) * t);
            }
        }
        d->g_nbed = b1;
        d->g_ncentre = v1;
        d->g_nbass = s1;
    }

    /* 5. Limiter with lookahead. need[0] belongs to the hop about to leave;
     *    the gain ramps down in time for every hop behind it. */
    for (c = 0; c < CH; c++)
        for (i = 0; i < n; i++) peak = maxf(peak, absf(x[c][i]));
    need = active && peak > CEILING ? CEILING / peak : 1.f;
    for (i = 0; i < LOOKAHEAD; i++) d->need[i] = d->need[i + 1];
    d->need[LOOKAHEAD] = need;
    /* Gain at the end of the leaving hop: low enough for it and the next
     * one, and on the way down to later ones. */
    to = minf(d->need[0], d->need[1]);
    for (i = 2; i <= LOOKAHEAD; i++) {
        float w = (float)(LOOKAHEAD + 1 - i) / (float)LOOKAHEAD;
        to = minf(to, 1.f - (1.f - d->need[i]) * w);
    }
    if (to < d->g_lim) g1 = to;
    else g1 = minf(to, approach(d->g_lim, 1.f, per_hop(d, 0.12f)));
    g0 = d->g_lim;
    d->g_lim = g1;
    for (c = 0; c < CH; c++)
        for (i = 0; i < n; i++) {
            float t = (i + 1) * inv, y = q[c][i];
            d->out[c][i] = g0 == 1.f && g1 == 1.f ? y : y * (g0 + (g1 - g0) * t);
            q[c][i] = x[c][i];
        }
    d->qpos = (d->qpos + 1) % LOOKAHEAD;
    flush_states(d);
}

/* ---- LADSPA ----------------------------------------------------------- */

static LADSPA_Handle instantiate(const LADSPA_Descriptor *desc, unsigned long rate)
{
    Dsp *d = calloc(1, sizeof(Dsp));
    int m;
    (void)desc;
    if (!d) return NULL;
    d->rate = rate ? (double)rate : 48000.0;
    m = (int)(d->rate / 48000.0 + 0.5);
    if (m < 1) m = 1;
    d->hop = BASE_HOP * m;
    if (d->hop > MAX_HOP) d->hop = MAX_HOP;
    d->hop_s = (float)(d->hop / d->rate);
    d->k1 = kshelf(d->rate);
    d->k2 = highpass(d->rate, 38.135, 0.5003);
    d->step_lo = bandpass(d->rate, 260.0, 0.8);
    d->step_hi = bandpass(d->rate, 3200.0, 0.7);
    d->speech = bandpass(d->rate, 1100.0, 0.4);
    d->presence = bandpass(d->rate, 2800.0, 0.7);
    d->c_bass = 1.f - exp2_fast((float)(-9.0647 * 120.0 / d->rate));
    d->c_rumble = 1.f - exp2_fast((float)(-9.0647 * 80.0 / d->rate));
    d->g_level = d->g_step_all = d->g_rumble = d->g_centre = d->g_duck = 1.f;
    d->g_nbed = d->g_ncentre = d->g_nbass = 1.f;
    reset_state(d);
    return d;
}

static void connect_port(LADSPA_Handle h, unsigned long port, LADSPA_Data *data)
{
    if (port < N_PORTS) ((Dsp *)h)->port[port] = data;
}

/* The leveler's gain is kept: PipeWire re-activates the graph after every
 * pause, and the same source usually carries on. */
static void activate(LADSPA_Handle h) { reset_state((Dsp *)h); }

static void run(LADSPA_Handle h, unsigned long n)
{
    Dsp *d = (Dsp *)h;
    unsigned long i = 0;
    int c, k;
    while (i < n) {
        int len = d->hop - d->fill;
        if ((unsigned long)len > n - i) len = (int)(n - i);
        /* All inputs are read before any output is written, as the host may
         * use the same buffer for both. */
        for (c = 0; c < CH; c++) {
            const float *in = d->port[c];
            for (k = 0; k < len; k++) {
                float v = in ? in[i + k] : 0.f;
                /* One bad sample must not poison the filters for good. */
                d->in[c][d->fill + k] = v > -1e6f && v < 1e6f ? v : 0.f;
            }
        }
        for (c = 0; c < CH; c++) {
            float *out = (float *)d->port[CH + c];
            if (out)
                for (k = 0; k < len; k++) out[i + k] = d->out[c][d->fill + k];
        }
        d->fill += len;
        i += len;
        if (d->fill == d->hop) {
            process_hop(d);
            d->fill = 0;
        }
    }
}

static void cleanup(LADSPA_Handle h) { free(h); }

#define AUDIO_IN (LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO)
#define AUDIO_OUT (LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO)
#define CTRL (LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL)
#define RANGE (LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE)

static const LADSPA_PortDescriptor port_kinds[N_PORTS] = {
    AUDIO_IN, AUDIO_IN, AUDIO_IN, AUDIO_IN, AUDIO_IN, AUDIO_IN, AUDIO_IN, AUDIO_IN,
    AUDIO_OUT, AUDIO_OUT, AUDIO_OUT, AUDIO_OUT, AUDIO_OUT, AUDIO_OUT, AUDIO_OUT, AUDIO_OUT,
    CTRL, CTRL, CTRL, CTRL, CTRL, CTRL, CTRL, CTRL, CTRL,
};

static const char *const port_names[N_PORTS] = {
    "In FL", "In FR", "In FC", "In LFE", "In RL", "In RR", "In SL", "In SR",
    "Out FL", "Out FR", "Out FC", "Out LFE", "Out RL", "Out RR", "Out SL", "Out SR",
    "Bypass", "Level", "Level target", "Level boost", "Footsteps", "Dialogue",
    "Night", "Night strength", "Night bass",
};

static const LADSPA_PortRangeHint port_hints[N_PORTS] = {
    [2 * CH + C_BYPASS] = {RANGE | LADSPA_HINT_DEFAULT_0, 0, 1},
    [2 * CH + C_LEVEL_ON] = {RANGE | LADSPA_HINT_DEFAULT_0, 0, 1},
    [2 * CH + C_LEVEL_TARGET] = {RANGE | LADSPA_HINT_DEFAULT_MIDDLE, -40, -10},
    [2 * CH + C_LEVEL_BOOST] = {RANGE | LADSPA_HINT_DEFAULT_MIDDLE, 0, 20},
    [2 * CH + C_FOOTSTEPS] = {RANGE | LADSPA_HINT_DEFAULT_0, 0, 1},
    [2 * CH + C_DIALOGUE] = {RANGE | LADSPA_HINT_DEFAULT_0, 0, 1},
    [2 * CH + C_NIGHT_ON] = {RANGE | LADSPA_HINT_DEFAULT_0, 0, 1},
    [2 * CH + C_NIGHT] = {RANGE | LADSPA_HINT_DEFAULT_MIDDLE, 0, 1},
    [2 * CH + C_NIGHT_BASS] = {RANGE | LADSPA_HINT_DEFAULT_MINIMUM, 0, 24},
};

static const LADSPA_Descriptor descriptor = {
    .UniqueID = 0x5354,
    .Label = "surround_tuner_dynamics",
    .Properties = LADSPA_PROPERTY_HARD_RT_CAPABLE,
    .Name = "Surround Tuner dynamics (7.1)",
    .Maker = "Surround Tuner contributors",
    .Copyright = "GPL-3.0-or-later",
    .PortCount = N_PORTS,
    .PortDescriptors = port_kinds,
    .PortNames = port_names,
    .PortRangeHints = port_hints,
    .instantiate = instantiate,
    .connect_port = connect_port,
    .activate = activate,
    .run = run,
    .cleanup = cleanup,
};

__attribute__((visibility("default"))) const LADSPA_Descriptor *ladspa_descriptor(unsigned long index)
{
    return index == 0 ? &descriptor : NULL;
}
