"""
Séquences de couleurs des lampes (Hue et LSC / Smart Life) : joue les couleurs en boucle pendant quelques secondes,
puis remet chaque lampe comme avant. Deux séquences sur la même lampe passent l'une après l'autre, sinon la deuxième
prendrait une couleur de la première pour l'état de départ. Une commande manuelle arrête la séquence, sans retour en arrière.

Un « pilote » (hue.Hue ou tuya.Lamps) fournit seq_ready, seq_snap, seq_step et seq_restore.
"""
import threading
import time

MAX_JOBS = 10


class Job:
    def __init__(self, driver, action, members):
        self.driver, self.a, self.members = driver, action, members
        self.stop = threading.Event()
        self.lock = threading.Lock()  # tenu pendant un ordre à la lampe : l'annulation attend qu'il soit parti


class Sequences:
    def __init__(self):
        self.cond = threading.Condition()
        self.jobs = []  # dans l'ordre d'arrivée

    def play(self, driver, action):
        """Vérifie que la lampe répond et gère la couleur (sinon exception), puis joue en arrière-plan."""
        job = Job(driver, action, driver.seq_ready(action["target"]))
        with self.cond:
            if len(self.jobs) >= MAX_JOBS:
                raise ValueError("trop de séquences de lampes en attente")
            self.jobs.append(job)
        threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def cancel(self, members):
        """Commande manuelle : elle passe avant les séquences de ces lampes."""
        with self.cond:
            hit = [j for j in self.jobs if j.members & members]
            for j in hit:
                j.stop.set()
            self.cond.notify_all()
        for j in hit:
            with j.lock:
                pass

    def wait(self, timeout):
        """Attend la fin de toutes les séquences."""
        with self.cond:
            return self.cond.wait_for(lambda: not self.jobs, timeout)

    def _turn(self, job):
        before = self.jobs[:self.jobs.index(job)]
        return job.stop.is_set() or not any(j.members & job.members for j in before)

    def _run(self, job):
        a, d, snap = job.a, job.driver, None
        try:
            with self.cond:
                self.cond.wait_for(lambda: self._turn(job))
            with job.lock:
                if job.stop.is_set():
                    return
                snap = d.seq_snap(a["target"])
            # Une pièce Hue entière n'accepte qu'environ un ordre par seconde
            pause = max(a["ms"], 1000 if a["target"].startswith("group:") else 0) / 1000
            end, i = time.monotonic() + a["secs"], 0
            while time.monotonic() < end:
                t = time.monotonic()
                with job.lock:
                    if job.stop.is_set():
                        return
                    d.seq_step(a["target"], a["colors"][i % len(a["colors"])], a["bri"])
                i += 1
                if job.stop.wait(max(0.05, min(end, t + pause) - time.monotonic())):
                    return
        except Exception as e:
            print(f"[lampes] séquence interrompue : {e}")
        finally:
            try:
                with job.lock:
                    if snap is not None and not job.stop.is_set():
                        d.seq_restore(snap)
            except Exception as e:
                print(f"[lampes] retour à l'état de départ impossible : {e}")
            with self.cond:
                self.jobs.remove(job)
                self.cond.notify_all()
