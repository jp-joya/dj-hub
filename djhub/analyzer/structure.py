"""Grid de beats, secciones (breaks/drops) y hot cues para música electrónica 4/4.

Idea: en techno/trance/psy la estructura se lee en el bajo. Un break es cuando el
kick+bajo desaparece; un drop es cuando vuelve. Todo se mide por compás y se
alinea al grid, así los cues caen exactamente en el "1".
"""
import numpy as np
import librosa

SR = 22050
HOP = 512
NFFT = 2048

LOW = (35, 130)      # kick + bajo
MID = (130, 2500)
HIGH = (2500, 10000)

MIN_BREAK_BARS = 4   # breaks más cortos se ignoran (fills, pre-drops)
MIN_DROP_BARS = 4
FULL_DB = 5          # compás 'full' = bajo a menos de 5 dB del nivel típico del drop
STOP_DB = 20         # compás 'stop' = bajo 20 dB por debajo (marca de drop aunque sea 1 compás)
OUTRO_BARS = 16      # cue de salida: 16 compases antes de que se acabe el kick
BPM_MIN, BPM_MAX = 95, 205   # hi-tech psy llega a ~200
BPM_REAL_MIN = 115           # por debajo puede ser medio tiempo (hardcore/uptempo a 180-220), pero solo se duplica si el bombo lo confirma
MEDIO_PULSO_MIN = 0.5        # graves en los medios pulsos / en los pulsos: menos que esto = el doble está vacío a medias (dembow)
MEDIO_PULSO_MIN_EXT = 0.7    # con el grid de VirtualDJ se pide evidencia más clara para duplicar


def _band(S, freqs, lo, hi):
    m = (freqs >= lo) & (freqs < hi)
    return S[m].sum(axis=0)


def _db(x):
    return 10 * np.log10(np.maximum(x, 1e-12))


ONSET_LAG = 0.035   # el flujo de graves llega ~35 ms tarde respecto al golpe real


def _grid_scores(env, fps, period, nphase=48):
    """Contraste medio del envolvente en los beats para cada fase. -> (score, fase)"""
    dur = env.size / fps
    k = np.arange(int(dur / period))
    ph = np.linspace(0, period, nphase, endpoint=False)
    idx = np.rint((ph[:, None] + k[None, :] * period) * fps).astype(int)
    idx = np.clip(idx, 0, env.size - 1)
    sc = env[idx].mean(axis=1) / (env.mean() + 1e-9)
    i = int(np.argmax(sc))
    return float(sc[i]), float(ph[i])


def _medios_pulsos(sig, fps, period):
    """Cuánto pega `sig` (flujo de graves) en los medios pulsos de un grid lento respecto a sus pulsos:
    ~1 = el doble de tempo tiene un golpe en cada pulso (hardcore a 200), ~0,4 o menos = la mitad de los
    pulsos del doble están vacíos (dembow a 97, no a 194)."""
    _, ph = _grid_scores(sig, fps, period, nphase=96)
    k = np.arange(int(sig.size / fps / period))

    def at(off):
        c = np.rint((ph + off + k * period) * fps).astype(int)
        return np.max([sig[np.clip(c + d, 0, sig.size - 1)] for d in (-1, 0, 1)], axis=0)
    return float(at(period / 2).mean() / (at(0).mean() + 1e-9))


def _best_near(env, fps, bpm, rel=0.015, step=0.01):
    best = (-1.0, None, None)
    for b in np.arange(bpm * (1 - rel), bpm * (1 + rel), step):
        sc, ph = _grid_scores(env, fps, 60.0 / b)
        if sc > best[0]:
            best = (sc, 60.0 / b, ph)
    return best


def fit_grid(env, onset_env, fps, ext=None):
    """Elige grid. ext=(periodo, anchor) de VirtualDJ/rekordbox.
    Devuelve (periodo, anchor, fuente, aviso)."""
    def prior(period):  # electrónica de club: preferir ~145 BPM ante ambigüedad de octava
        return np.exp(-0.5 * (np.log2((60.0 / period) / 145.0) / 0.45) ** 2)

    # barrido grueso BPM_MIN-BPM_MAX, luego refinamiento de los mejores picos
    grid_bpm = np.arange(BPM_MIN, BPM_MAX, 0.1)
    coarse = np.array([_grid_scores(env, fps, 60.0 / b, nphase=24)[0] for b in grid_bpm])
    order = np.argsort(-coarse)
    cands = []
    for i in order:
        if all(abs(grid_bpm[i] - c) > 1.0 for c in cands):
            cands.append(grid_bpm[i])
        if len(cands) == 6:
            break
    if ext:
        cands.append(60.0 / ext[0])
    scored = []
    for c in cands:
        sc, per, ph = _best_near(env, fps, c, rel=0.004, step=0.01)
        rb = round(60.0 / per)  # los productores casi siempre usan BPM enteros
        if abs(60.0 / per - rb) <= 0.2:
            isc, iph = _grid_scores(env, fps, 60.0 / rb, nphase=96)
            if isc >= 0.97 * sc:
                sc, per, ph = isc, 60.0 / rb, iph
        scored.append((sc, per, ph))
    scored.sort(key=lambda x: -x[0] * prior(x[1]))
    best = scored[0]
    fit_grid.perceived_bpm = 60.0 / best[1]
    if ext:
        ext_bpm = 60.0 / ext[0]
        near = max((x for x in scored if abs(60.0 / x[1] - ext_bpm) / ext_bpm < 0.02),
                   key=lambda x: x[0], default=None)
        if near and near[0] >= 0.85 * best[0]:
            best = near  # misma "octava" que VirtualDJ si es casi igual de buena
            exact, _ = _grid_scores(env, fps, ext[0], nphase=96)
            if exact >= 0.93 * near[0] or abs(60.0 / near[1] - ext_bpm) < 0.02:
                return ext[0], ext[1], "externo", None
            aviso = f"BPM de VirtualDJ ({ext_bpm:.2f}) no cuadra; usando {60/best[1]:.2f}"
        else:
            aviso = f"BPM de VirtualDJ ({ext_bpm:.2f}) parece errado; usando {60/best[1]:.2f}"
    else:
        aviso = None
    period, phase = best[1], best[2] - ONSET_LAG
    if ext:  # conservar el "1" de VirtualDJ: beat propio más cercano a su anchor
        n = round((ext[1] - phase) / period)
        phase = phase + n * period
    return period, phase, "propio", aviso


def _ac(envs, lag):
    """Autocorrelación media de los flujos con retardo `lag` (en frames, ±1)."""
    tot = 0.0
    for f in envs:
        n, l0, best = len(f), int(round(lag)), -1.0
        for L in (l0 - 1, l0, l0 + 1):
            if 0 < L < n:
                best = max(best, float((f[:-L] * f[L:]).sum() / ((f * f).sum() + 1e-9) * n / (n - L)))
        tot += best
    return tot / len(envs)


def _bpm_por_compas(S, freqs, fps, rango, paso=0.25):
    """BPM dentro de `rango` (min, max) por repetición del compás: el patrón se repite cada 4 pulsos, y eso no
    depende de qué golpe pega más fuerte (el detector de grid confunde el dembow 4:3 o 3:2).
    Puntaje = ac(compás) + 0,5·ac(2 compases) + 0,5·ac(pulso), con el flujo de LOW, MID y HIGH.
    -> (bpm, dudoso): dudoso si el mejor puntaje es < 0,3 o no supera en 1,15 veces al mejor otro tempo."""
    envs = []
    for b in (LOW, MID, HIGH):
        d = _db(_band(S, freqs, *b))
        f = np.maximum(0, np.diff(d, prepend=d[0]))
        f = np.minimum(f, np.percentile(f, 99))
        envs.append(f - f.mean())
    bs = np.arange(rango[0], rango[1] + 0.01, paso)
    sc = np.array([_ac(envs, fps * 240 / b) + 0.5 * _ac(envs, fps * 480 / b) + 0.5 * _ac(envs, fps * 60 / b)
                   for b in bs])
    i = int(np.argmax(sc))
    otros = [sc[j] for j in range(len(bs)) if abs(bs[j] - bs[i]) > 3]
    dudoso = bool(sc[i] < 0.3 or (otros and sc[i] < 1.15 * max(otros)))
    return float(bs[i]), dudoso


def _reajustar(env, fps, bpm, grid=None, rel=0.004):
    """Grid cerca de `bpm` (BPM entero si casi empata, como fit_grid). -> (periodo, anchor)"""
    sc, per, ph = _best_near(env, fps, bpm, rel=rel, step=0.01)
    rb = round(60.0 / per)
    if abs(60.0 / per - rb) <= 0.2:
        isc, iph = _grid_scores(env, fps, 60.0 / rb, nphase=96)
        if isc >= 0.97 * sc:
            per, ph = 60.0 / rb, iph
    anchor = ph - ONSET_LAG
    if grid:   # conservar el "1" de VirtualDJ
        anchor += round((grid[1] - anchor) / per) * per
    return per, anchor


def _runs(mask):
    """[(inicio, fin_exclusivo, valor)] de un array booleano."""
    out, start = [], 0
    for i in range(1, len(mask) + 1):
        if i == len(mask) or mask[i] != mask[start]:
            out.append((start, i, bool(mask[start])))
            start = i
    return out


def analyze(y, grid=None, rango=None):
    """grid=(beat_period_s, anchor_s) opcional, p.ej. leído de VirtualDJ. rango=(min, max) de BPM del género
    (core/genres.py, p. ej. reggaeton): el BPM se elige dentro del rango por repetición de compás
    (`_bpm_por_compas`) y se marca `bpm_dudoso` si no es claro. Sin rango no cambia nada (la electrónica va sin él)."""
    duration = len(y) / SR
    S = np.abs(librosa.stft(y, n_fft=NFFT, hop_length=HOP)) ** 2
    freqs = librosa.fft_frequencies(sr=SR, n_fft=NFFT)
    fps = SR / HOP
    times = np.arange(S.shape[1]) / fps

    low, mid, high = (_band(S, freqs, *b) for b in (LOW, MID, HIGH))
    total = S.sum(axis=0)

    low_flux = np.maximum(0, np.diff(_db(low), prepend=_db(low)[0]))
    full_flux = librosa.onset.onset_strength(S=librosa.power_to_db(S), sr=SR)
    env = (low_flux / (low_flux.max() + 1e-9)) * (full_flux / (full_flux.max() + 1e-9))
    period, anchor, fuente, aviso = fit_grid(env, full_flux, fps, ext=grid)
    # Octava: el bajo decide si es medio tiempo. Solo se duplica (o se deja el doble) si el bombo
    # también pega en los medios pulsos.
    bpm = 60.0 / period
    if bpm < BPM_REAL_MIN:
        minimo = MEDIO_PULSO_MIN_EXT if fuente == "externo" else MEDIO_PULSO_MIN
        if _medios_pulsos(low_flux, fps, period) >= minimo:   # medio tiempo -> tempo real (el anchor sigue siendo un "1")
            period /= 2
            fuente, aviso = "propio", f"BPM duplicado (medio tiempo detectado): {60.0 / period:.2f}"
            fit_grid.perceived_bpm = 60.0 / period
        elif fuente == "externo":
            fit_grid.perceived_bpm = bpm   # se queda el tempo de VirtualDJ, no la octava que prefería el prior
    elif fuente == "propio" and bpm >= 2 * BPM_MIN:
        slow = period * 2
        if _medios_pulsos(low_flux, fps, slow) < MEDIO_PULSO_MIN:   # el doble elegido por el prior no se sostiene
            period = slow
            anchor = _grid_scores(env, fps, period, nphase=96)[1] - ONSET_LAG
            if grid:
                anchor += round((grid[1] - anchor) / period) * period
            aviso = f"BPM a medio tiempo (el bombo no pega en cada pulso): {60.0 / period:.2f}"
            fit_grid.perceived_bpm = 60.0 / period
    dudoso = False
    if rango:   # el género manda: el compás decide siempre (el BPM de arriba puede estar dentro del rango y mal)
        bpm = 60.0 / period
        nuevo, dudoso = _bpm_por_compas(S, freqs, fps, rango)
        if grid and abs(60.0 / grid[0] - nuevo) <= 0.01 * nuevo:
            period, anchor, fuente = grid[0], grid[1], "externo"     # el de VirtualDJ ya coincide
            aviso = None
        else:
            period, anchor = _reajustar(env, fps, nuevo, grid, rel=0.012)
            fuente = "propio"
            aviso = f"BPM ajustado al género ({bpm:.1f} -> {60.0 / period:.1f})" if abs(bpm - 60.0 / period) > 0.5 else None
        fit_grid.perceived_bpm = 60.0 / period
    own_grid = fuente == "propio" and grid is None

    # beats en todo el track (el anchor puede ser negativo o estar a la mitad)
    k0 = int(np.ceil(-anchor / period))
    k1 = int((duration - anchor) / period)
    beat_t = anchor + np.arange(k0, k1 + 1) * period
    beat_k = np.arange(k0, k1 + 1)  # índice de beat relativo al anchor

    def per_beat(x):
        idx = np.clip((beat_t * fps).astype(int), 0, x.size - 1)
        idx_end = np.clip(((beat_t + period) * fps).astype(int), 1, x.size)
        return np.array([x[a:max(a + 1, b)].mean() for a, b in zip(idx, idx_end)])

    # graves: promedio en dB (capta el bajo sostenido entre kicks; un intro de solo kick
    # tiene picos tan fuertes como el drop, pero mucho menos bajo continuo)
    bl = per_beat(_db(low))
    bm, bt = (_db(per_beat(x)) for x in (mid, total))

    # downbeat: con grid externo el anchor es el "1"; si no, el desfase con más cambios
    if own_grid:
        nov = np.abs(np.diff(bl, prepend=bl[0])) + np.abs(np.diff(bm, prepend=bm[0]))
        offset = int(np.argmax([nov[(beat_k % 4) == o].sum() for o in range(4)]))
    else:
        offset = 0
    first = np.argmax((beat_k - offset) % 4 == 0)
    nbars = (len(beat_t) - first) // 4
    bar_beats = first + 4 * np.arange(nbars)
    bar_t = beat_t[bar_beats]

    def per_bar(b):
        return np.array([b[i:i + 4].mean() for i in bar_beats])

    L, T = per_bar(bl), per_bar(bt)
    loud = T.max()
    sounding = T > loud - 35
    ref_low = np.percentile(L[sounding], 90)
    full = (L >= ref_low - FULL_DB) & sounding
    deep = L < ref_low - STOP_DB          # "stop": el bajo desaparece de verdad

    # limpiar: huecos cortos dentro de "full" son fills (salvo stops); full aislados cortos no son drops
    runs = _runs(full)
    for i, (a, b, v) in enumerate(runs):
        inner = 0 < i < len(runs) - 1
        if not v and inner and b - a < MIN_BREAK_BARS and not deep[a:b].any():
            full[a:b] = True
    runs = _runs(full)
    for i, (a, b, v) in enumerate(runs):
        if v and b - a < 2 and 0 < i < len(runs) - 1:
            full[a:b] = False
    runs = _runs(full)

    full_runs = [(a, b) for a, b, v in runs if v and b - a >= MIN_DROP_BARS]
    cues, sections = [], []
    if full_runs:
        kick_in, kick_out = full_runs[0][0], full_runs[-1][1]
        intro = int(np.argmax(sounding))
        if grid is not None and anchor >= 0:  # el anchor del software suele ser el primer kick
            ab = int(np.argmin(np.abs(bar_t - anchor)))
            if 0 < ab - intro <= 4 and abs(bar_t[ab] - anchor) < period / 2:
                intro = ab

        def snap(bar):  # alinear a frases de 4 compases si está a 1 compás
            r = (bar - kick_in) % 4
            if r == 1:
                return bar - 1
            if r == 3:
                return bar + 1
            return bar

        longs, stops = [], []  # (inicio_break, drop, largo)
        for a, b, v in runs:
            if v or a <= kick_in or b > kick_out:
                continue
            nxt = [fr for fr in full_runs if fr[0] >= b]
            if not nxt:
                continue
            d = snap(nxt[0][0])
            if b - a >= MIN_BREAK_BARS:
                br = snap(a)
                if br >= d:
                    br = a
                if longs and d == longs[-1][1]:
                    continue  # dos breaks con un relleno corto en medio = un solo break
                longs.append((br, d, b - a))
            elif deep[a:b].any():
                # stop corto: solo cuenta si el drop cae en frase de 8 compases, el drop
                # que sigue dura >= 8 compases y no está pegado al inicio ni al final
                if (d - kick_in) % 8 == 0 and nxt[0][1] - nxt[0][0] >= 8 \
                        and d - kick_in >= 16 and kick_out - d >= 16:
                    stops.append((a, d, b - a, float(L[a:b].min())))
        big = sorted([c for c in longs if c[2] >= 8], key=lambda c: -c[2])
        small = sorted([c for c in longs if c[2] < 8], key=lambda c: -c[2])
        chosen = big[:3]
        if len(chosen) < 2:
            chosen += small[:2 - len(chosen)]
        if len(chosen) < 2:  # temas sin breaks largos: el drop se marca con un stop
            used = {c[1] for c in chosen}
            stops.sort(key=lambda c: (-c[2], c[3]))  # el stop más largo y profundo
            chosen += [c[:3] for c in stops if c[1] not in used][:2 - len(chosen)]
        chosen.sort()
        breaks = [c[0] for c in chosen]
        drops = [c[1] for c in chosen]

        cues.append((1, "Intro", intro))
        if kick_in - intro >= 4:
            cues.append((2, "Entrada", snap(kick_in)))
        slot = 3
        for i, (br, dr) in enumerate(zip(breaks, drops), 1):
            if i <= 2:
                cues.append((slot, f"Break {i}", br))
                cues.append((slot + 1, f"Drop {i}", dr))
                slot += 2
            elif i == 3:
                cues.append((7, "Drop 3", dr))
        last_ref = drops[-1] if drops else kick_in
        outro = kick_in + ((kick_out - OUTRO_BARS - kick_in) // 8) * 8
        if outro - last_ref >= 8:
            cues.append((8, "Outro", outro))

        for a, b, v in runs:
            sections.append({"desde_compas": int(a), "hasta_compas": int(b),
                             "tipo": "full" if v else ("silencio" if not sounding[a:b].any() else "break")})

    cue_list = [{"slot": s, "nombre": n, "compas": int(bar),
                 "pos": round(float(bar_t[bar]), 6)} for s, n, bar in cues if 0 <= bar < nbars]

    # --- features para energía (solo las partes "full": el cuerpo del track) ---
    fb = np.where(full)[0] if full.any() else np.arange(nbars)
    fmask = np.zeros(times.size, bool)
    for j in fb:
        a = int(bar_t[j] * fps)
        fmask[a:a + int(4 * period * fps)] = True
    fmask = fmask[:times.size]
    Sf = S[:, fmask] if fmask.any() else S
    midm = (freqs >= 130) & (freqs < 5000)
    flat = librosa.feature.spectral_flatness(S=np.sqrt(Sf[midm]) + 1e-10).mean()
    cent = librosa.feature.spectral_centroid(S=np.sqrt(Sf), sr=SR).mean()
    hi_flux = np.maximum(0, np.diff(_db(high), prepend=_db(high)[0]))
    perc = float(hi_flux[fmask].mean()) if fmask.any() else float(hi_flux.mean())

    features = {
        "bpm": round(fit_grid.perceived_bpm, 2),   # tempo percibido (corrige medio tempo)
        "loud_db": round(float(T[fb].mean()), 2),
        "low_ratio_db": round(float((L - T)[fb].mean()), 2),
        "centroid_hz": round(float(cent), 1),
        "flatness": round(float(flat), 5),
        "perc": round(perc, 3),
        "full_ratio": round(float(full.sum() / max(1, sounding.sum())), 3),
    }
    return {
        "duracion": round(duration, 3),
        "bpm": features["bpm"],
        "grid": {"periodo": round(float(period), 6), "anchor": round(float(anchor), 6),
                 "fuente": fuente},
        "aviso": aviso,
        "bpm_dudoso": bool(dudoso),
        "compases": int(nbars),
        "secciones": sections,
        "cues": cue_list,
        "features": features,
    }
