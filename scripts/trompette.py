"""Synthèse de fanfare de trompette (numpy seulement, aucun échantillon externe).

Ce qui rapproche le son d'une vraie trompette :
  - spectre riche en harmoniques, qui s'éclaircit quand la note gagne en volume
    (les harmoniques aiguës arrivent après la fondamentale) ;
  - attaque avec un léger glissando montant (la note « monte » vers sa hauteur) ;
  - petit souffle bruité à l'attaque ;
  - vibrato qui ne démarre qu'après l'attaque, sur les notes longues ;
  - réverbération courte de salle.
"""
import wave

import numpy as np

SR = 24000


def note(freq, dur, vol=1.0, legato=False):
    n = int(SR * dur)
    t = np.arange(n) / SR
    att = 0.025 if legato else 0.045
    rel = min(0.12, dur * 0.35)

    # enveloppe d'amplitude : montée rapide, léger tassement, extinction
    env = np.ones(n)
    a = int(SR * att)
    env[:a] = np.linspace(0, 1, a) ** 0.7
    env *= 1 - 0.15 * (1 - np.exp(-t / 0.25))
    r = int(SR * rel)
    env[-r:] *= np.linspace(1, 0, r) ** 1.5

    # hauteur : glissando d'attaque (-40 cents → 0) + vibrato tardif
    scoop = -0.023 * np.exp(-t / 0.035)
    vib_depth = 0.004 * np.clip((t - 0.18) / 0.25, 0, 1) if dur > 0.4 else 0
    vib = vib_depth * np.sin(2 * np.pi * 5.6 * t)
    inst_f = freq * 2 ** (scoop + vib)
    phase = 2 * np.pi * np.cumsum(inst_f) / SR

    # harmoniques : la brillance suit l'enveloppe
    sig = np.zeros(n)
    for k in range(1, 16):
        if freq * k > SR / 2 - 500:
            break
        base = 1 / k ** 0.9
        bright = env ** (1 + 0.35 * (k - 1))
        sig += base * bright * np.sin(k * phase + 0.3 * k)

    # souffle d'attaque
    rng = np.random.default_rng(int(freq * 10))
    noise = rng.standard_normal(n) * np.exp(-t / 0.03) * 0.08
    noise = np.convolve(noise, np.ones(6) / 6, mode="same")

    out = sig / 4.5 + noise
    return out * vol


def reverb(x, wet=0.16, decay=0.28):
    """Réverbération de petite salle : réponse impulsionnelle bruitée qui décroît."""
    rng = np.random.default_rng(7)
    n_ir = int(SR * decay * 3)
    t = np.arange(n_ir) / SR
    ir = rng.standard_normal(n_ir) * np.exp(-t / decay)
    ir[: int(SR * 0.012)] = 0  # pré-délai
    ir /= np.sqrt(np.sum(ir ** 2))
    n = len(x) + n_ir
    size = 1 << (n - 1).bit_length()
    wet_sig = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:n]
    return np.pad(x, (0, n_ir)) + wet * wet_sig


def sequence(notes, chord=None, chord_dur=0.0):
    parts = []
    for i, (f, d) in enumerate(notes):
        parts.append(note(f, d, legato=i > 0 and d < 0.2))
    if chord:
        c = sum(note(f, chord_dur, vol=0.75) for f in chord) / len(chord) * 1.6
        parts.append(c)
    x = np.concatenate(parts + [np.zeros(int(SR * 0.4))])
    x = reverb(x)
    return x / (np.max(np.abs(x)) + 1e-9) * 0.7


def write_wav(path, x):
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# sol3 = 392 Hz, do4 = 523 Hz, mi4 = 659 Hz, sol4 = 784 Hz
JINGLE_COURT = [(392, 0.13), (523, 0.55)]
JINGLE_LONG = [(392, 0.12), (392, 0.12), (392, 0.12), (523, 0.5),
               (392, 0.14), (523, 0.14), (659, 0.6)]
ACCORD_FINAL = [523, 659, 784]
