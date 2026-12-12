"""
Fabrique les sons inclus du soundboard dans app/sons/ (pour la personne qui développe le Stream Deck).
Tout est calculé ici : aucun échantillon repris ailleurs, donc aucun droit d'auteur à demander.

  python dev/sons_inclus.py
"""
import math
import os
import random
import struct
import wave

SR = 32000
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "sons")
TAU = 2 * math.pi
R = random.Random(7)


def n(sec):
    return int(sec * SR)


def mix(dst, src, at=0.0, gain=1.0):
    o = n(at)
    if len(dst) < o + len(src):
        dst.extend([0.0] * (o + len(src) - len(dst)))
    for i, v in enumerate(src):
        dst[o + i] += v * gain
    return dst


def noise(sec):
    return [R.uniform(-1, 1) for _ in range(n(sec))]


def env(x, attack=0.002, decay=None, release=0.01):
    """Attaque, décroissance exponentielle (decay = temps pour perdre 63 %) et fin sans clic."""
    a, r, t = max(1, n(attack)), max(1, n(release)), len(x)
    return [v * min(1, i / a) * min(1, (t - i) / r) * (math.exp(-i / SR / decay) if decay else 1) for i, v in enumerate(x)]


def lowpass(x, freq):
    """freq : nombre, ou fonction du temps."""
    y, z, out = 0.0, 0.0, []
    k = None if callable(freq) else 1 - math.exp(-TAU * freq / SR)
    for i, v in enumerate(x):
        c = k if k is not None else 1 - math.exp(-TAU * freq(i / SR) / SR)
        y += c * (v - y)
        z += c * (y - z)
        out.append(z)
    return out


def highpass(x, freq):
    return [a - b for a, b in zip(x, lowpass(x, freq))]


def band(x, freq, q=3.0):
    """Passe-bande (filtre à variables d'état) ; freq : nombre ou fonction du temps."""
    lo = bp = 0.0
    out = []
    for i, v in enumerate(x):
        f = 2 * math.sin(math.pi * min(freq(i / SR) if callable(freq) else freq, SR / 6.5) / SR)
        lo += f * bp
        bp += f * (v - lo - bp / q)
        out.append(bp / q)
    return out


def table(harmonics):
    t = [sum(a * math.sin(TAU * h * i / 2048) for h, a in harmonics) for i in range(2048)]
    m = max(map(abs, t))
    return [v / m for v in t] + [t[0] / m]


SQUARE = table([(h, 1 / h) for h in range(1, 14, 2)])
SAW = table([(h, 1 / h) for h in range(1, 22)])
BRASS = table([(1, 1), (2, .85), (3, .8), (4, .6), (5, .45), (6, .33), (7, .24), (8, .17), (9, .12), (10, .08)])
HORN = table([(h, h ** -.45) for h in range(1, 19)])


def osc(tab, sec, freq):
    ph, out = 0.0, []
    for i in range(n(sec)):
        p = ph * 2048
        k = int(p)
        out.append(tab[k] + (tab[k + 1] - tab[k]) * (p - k))
        ph = (ph + (freq(i / SR) if callable(freq) else freq) / SR) % 1
    return out


def sine(sec, freq):
    ph, out = 0.0, []
    for i in range(n(sec)):
        out.append(math.sin(ph))
        ph += TAU * (freq(i / SR) if callable(freq) else freq) / SR
    return out


def reverb(x, size=1.0, wet=0.25, tail=0.8):
    x = x + [0.0] * n(tail)
    acc = [0.0] * len(x)
    for d, g in ((.0297, .80), (.0371, .78), (.0411, .76), (.0437, .74)):
        k = n(d * size)
        buf, j = [0.0] * k, 0
        for i, v in enumerate(x):
            o = buf[j]
            buf[j] = v + o * g
            j = (j + 1) % k
            acc[i] += o * .25
    for d in (.005, .0017):
        k = n(d)
        buf, j = [0.0] * k, 0
        for i, v in enumerate(acc):
            o = buf[j]
            buf[j] = v + o * .7
            acc[i] = o - .7 * buf[j]
            j = (j + 1) % k
    return [a + wet * b for a, b in zip(x, acc)]


def note(name):
    s = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[name[0]]
    s += 1 if "#" in name else -1 if "b" in name else 0
    return 440 * 2 ** ((s + 12 * (int(name[-1]) + 1) - 69) / 12)


# ---- Batterie ----
def tom(f, sec=.35):
    return env(sine(sec, lambda t: f * (1 + .6 * math.exp(-t / .03))), .001, sec / 3)


def snare(sec=.22):
    a = env(highpass(noise(sec), 1500), .001, .05)
    return mix(a, env(sine(sec, 190), .001, .05), gain=.7)


def crash(sec=1.6, decay=.45):
    x = [0.0] * n(sec)
    for f in (2490, 3157, 3713, 4261, 5107, 6373, 7411, 8629):
        mix(x, sine(sec, f * R.uniform(.98, 1.02)), gain=.10)
    mix(x, highpass(noise(sec), 5000), gain=.9)
    return env(x, .001, decay, .2)


def brass(f, sec, vib=0.0, slide=0.0, bright=2600):
    src = osc(BRASS, sec, lambda t: f * (1 + vib * math.sin(TAU * 5.5 * t) * min(1, t * 3)) * 2 ** (-slide * (t / sec) ** 2 / 12))
    return env(lowpass(src, lambda t: 400 + bright * min(1, t / .06)), .025, None, .07)


# ---- Les sons ----
def applaudissements():
    claps = [env(band(noise(.05), R.uniform(900, 2300), 1.6), .0007, R.uniform(.006, .013)) for _ in range(40)]
    out = [0.0] * n(4.2)
    for _ in range(45):
        t, step, g = R.uniform(0, .5), R.uniform(.19, .29), R.uniform(.3, 1)
        end = R.uniform(2.8, 4.0)
        while t < end:
            mix(out, R.choice(claps), t, g * min(1, (end - t) / .8))
            t += step * R.uniform(.88, 1.12)
    return reverb(out, 1.1, .35, .5)


def ba_dum_tss():
    out = mix([], tom(210, .3))
    mix(out, snare(.12), 0, .35)
    mix(out, tom(135, .4), .17, 1.1)
    mix(out, tom(62, .4), .50, 1.1)
    mix(out, snare(), .50, .6)
    return reverb(mix(out, crash(), .50, .9), .8, .15, .3)


def roulement():
    out, t = [], 0.0
    while t < 2.6:
        mix(out, snare(.12), t, (.18 + .6 * (t / 2.6) ** 1.5) * R.uniform(.85, 1.1))
        t += 1 / 24 * R.uniform(.94, 1.06)
    mix(out, tom(65, .5), 2.68, 1.2)
    return reverb(mix(out, crash(1.8, .55), 2.68, 1.1), .9, .18, .3)


def corne():
    def blast(sec):
        x = []
        for f in (370, 466.2, 468.9, 554.4):
            mix(x, osc(HORN, sec, lambda t, f=f: f * (1 - .05 * math.exp(-t / .02))), gain=.3)
        return env(band(x, 1500, .8), .008, None, .04)
    out = []
    for at, d in ((0, .14), (.2, .14), (.4, .14), (.62, 1.15)):
        mix(out, blast(d), at)
    return reverb([math.tanh(v * 3) for v in out], 1.1, .22, .6)


def buzzer():
    x = osc(SAW, .95, 116)
    mix(x, osc(SQUARE, .95, 123), gain=.8)
    return env(lowpass(x, 2400), .005, None, .05)


def bell(f, sec, decay):
    x = []
    for m, g, d in ((1, 1, 1), (2.0, .55, .7), (3.01, .28, .45), (4.2, .18, .3), (5.43, .1, .2)):
        mix(x, env(sine(sec, f * m), .001, decay * d, .05), gain=g)
    return x


def ding():
    return reverb(mix(mix([], bell(note("E6"), 1.2, .28)), bell(note("A6"), 1.4, .38), .13), .7, .18, .3)


def fanfare():
    out = []
    for at, names, d in ((0, ("G3", "B3", "D4"), .13), (.16, ("G3", "B3", "D4"), .13), (.32, ("G3", "B3", "D4"), .13),
                         (.48, ("C4", "E4", "G4", "C5"), 1.3)):
        for x in names:
            mix(out, brass(note(x), d, .004, 0, 4200), at, .3)
    mix(out, tom(98, .8), .48, .7)
    return reverb(mix(out, crash(1.6, .5), .48, .35), 1.2, .28, .7)


def trombone():
    out, at = [], 0
    for x, d in (("D4", .38), ("C#4", .38), ("C4", .38)):
        mix(out, brass(note(x), d, .004, .35, 1700), at)
        at += .42
    last = brass(note("B3"), 1.5, .028, 1.6, 1500)
    return reverb(mix(out, last, at), .9, .2, .5)


def suspense():
    out = []
    for at, names, d in ((0, ("C3", "G3", "C4"), .28), (.42, ("C3", "G3", "C4"), .28), (.84, ("F#2", "C3", "F#3", "C4", "Eb4"), 1.9)):
        for x in names:
            mix(out, brass(note(x), d, .008, 0, 2200), at, .32)
        mix(out, env(sine(.9, lambda t: 65 * (1 + .3 * math.exp(-t / .03))), .001, .3), at, .8)
    return reverb(out, 1.4, .4, 1.2)


def criquets():
    out = [0.0] * n(3.4)
    for t0, f, g, p in ((0, 4350, 1, .62), (.31, 4720, .35, .71)):
        t = t0
        while t < 3.1:
            for k in range(4):
                mix(out, env(sine(.022, f), .006, None, .009), t + k * .034, g * (.6 + .13 * k))
            t += p * R.uniform(.96, 1.04)
    return reverb(out, 1.0, .1, .2)


def boing():
    x = sine(1.1, lambda t: 150 + 170 * min(1, t / .25) + 70 * math.sin(TAU * (13 - 4 * t) * t) * math.exp(-t / .5))
    y = [math.tanh(2.2 * v) for v in x]
    return env(mix(y, sine(1.1, lambda t: 2.02 * (320 + 110 * math.sin(TAU * (13 - 4 * t) * t) * math.exp(-t / .5))), gain=.25), .003, .33, .08)


def chip(seq, step, last, duty=.8):
    out = []
    for k, x in enumerate(seq):
        d = last if k == len(seq) - 1 else step
        mix(out, env(osc(SQUARE, d * (1 if d == last else duty), note(x)), .002, d * .9, .01), k * step)
    echo = list(out)
    return mix(mix(out, echo, .13, .25), echo, .26, .1)


def piece():
    return chip(("G5", "C6", "G6"), .055, .5, 1)


def level_up():
    return chip(("C5", "E5", "G5", "C6", "D5", "F#5", "A5", "D6", "E6"), .075, .6)


def game_over():
    out = []
    for k, (x, d) in enumerate((("G4", .2), ("E4", .2), ("C4", .2), ("Ab3", .34), ("Bb3", .34), ("G3", 1.0))):
        at = (0, .22, .44, .66, 1.02, 1.38)[k]
        mix(out, env(osc(SQUARE, d, lambda t, f=note(x), l=k == 5: f * (1 + (.012 * math.sin(TAU * 6 * t) if l else 0))), .003, d, .03), at)
        mix(out, env(osc(SQUARE, d, note(x) / 2), .003, d, .03), at, .4)
    return out


def alerte():
    out = []
    for k in range(3):
        mix(out, env(osc(SQUARE, .25, 960), .004, None, .01), k * .52)
        mix(out, env(osc(SQUARE, .25, 720), .004, None, .01), k * .52 + .26)
    return lowpass(out, 3500)


def laser():
    out = []
    for k in range(3):
        mix(out, env(osc(SAW, .26, lambda t: 180 + 2900 * math.exp(-t / .055)), .001, .12, .02), k * .17, 1 - k * .15)
    return reverb(out, .8, .15, .3)


def explosion():
    x = lowpass(noise(2.6), lambda t: 120 + 5200 * math.exp(-t / .22))
    x = [math.tanh(5 * v) for v in env(x, .002, .75, .3)]
    return reverb(mix(x, env(sine(1.6, lambda t: 34 + 60 * math.exp(-t / .12)), .002, .5), gain=1.1), 1.4, .25, .8)


def gong():
    x = []
    for m, g, d, a in ((1, 1, 1.6, .004), (1.48, .6, 1.3, .02), (2.09, .65, 1.1, .05), (2.56, .5, .9, .09), (3.34, .45, .8, .14),
                       (4.21, .35, .6, .18), (5.37, .25, .45, .2), (6.8, .18, .3, .2)):
        mix(x, env(sine(4, 98 * m), a, d, .4), gain=g)
        mix(x, env(sine(4, 98 * m * 1.006), a, d, .4), gain=g * .6)
    return reverb(mix(x, env(lowpass(noise(.3), 900), .001, .04), gain=1.5), 1.4, .25, .5)


def whoosh():
    x = band(noise(.75), lambda t: 350 + 3300 * math.sin(math.pi * min(1, t / .75)) ** 2, 2.2)
    return [v * math.sin(math.pi * i / len(x)) ** 2 for i, v in enumerate(x)]


def scratch():
    def move(sec, f0, f1):
        shape = lambda t: f0 + (f1 - f0) * math.sin(math.pi * t / sec)  # noqa: E731
        x = osc(SAW, sec, shape)
        return env(mix([v * .6 for v in x], band(noise(sec), lambda t: shape(t) * 3.2, 3), gain=1.3), .004, None, .015)
    out = mix([], move(.13, 220, 900))
    mix(out, move(.10, 900, 260), .15)
    mix(out, move(.12, 200, 1100), .27)
    end = osc(SAW, .5, lambda t: 950 * math.exp(-t / .16) + 40)
    return highpass(mix(out, env(mix(end, band(noise(.5), lambda t: 2600 * math.exp(-t / .2) + 150, 3), gain=1.4), .003, .28, .05), .42, .9), 90)


def coeur():
    out = []
    for k in range(4):
        mix(out, env(sine(.3, lambda t: 52 + 45 * math.exp(-t / .025)), .004, .075), k * .85)
        mix(out, env(sine(.3, lambda t: 60 + 50 * math.exp(-t / .02)), .004, .06), k * .85 + .27, .7)
    return [math.tanh(2.2 * v) for v in mix(out, [0.0] * n(.1), len(out) / SR)]


SOUNDS = [("Applaudissements", applaudissements), ("Ba dum tss", ba_dum_tss), ("Roulement de tambour", roulement), ("Fanfare", fanfare),
          ("Trombone triste", trombone), ("Corne de stade", corne), ("Suspense", suspense), ("Criquets", criquets),
          ("Ding", ding), ("Buzzer", buzzer), ("Piece", piece), ("Level up", level_up), ("Game over", game_over), ("Alerte", alerte),
          ("Boing", boing), ("Laser", laser), ("Explosion", explosion), ("Gong", gong), ("Whoosh", whoosh), ("Scratch", scratch),
          ("Battement de coeur", coeur)]


def loudness(x):
    """Volume ressenti : moyenne des 400 ms les plus fortes, sans les très graves."""
    y, w = highpass(x, 150), n(.4)
    blocks = [sum(v * v for v in y[i:i + w]) / w for i in range(0, max(1, len(y) - w), w // 4)]
    return math.sqrt(max(blocks)) or 1e-9


def save(name, x):
    x = highpass(x, 25)
    g = .16 / loudness(x)
    peak = max(map(abs, x))
    if peak * g > 1.6:  # l'écrêtage doux ci-dessous ne doit pas trop déformer
        g = 1.6 / peak
    x = [.9 * math.tanh(v * g) for v in x]
    while len(x) > SR // 10 and abs(x[-1]) < .002:  # silence de fin
        x.pop()
    f = min(len(x), n(.03))
    for i in range(f):
        x[-1 - i] *= i / f
    with wave.open(os.path.join(OUT, name + ".wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * v)) for v in x))
    print(f"{name:22} {len(x) / SR:4.1f} s  crête {max(map(abs, x)):.2f}  volume {loudness(x):.3f}")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for title, make in SOUNDS:
        save(title, make())
