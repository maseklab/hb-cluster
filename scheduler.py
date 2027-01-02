# ==============================================================================
# HB CLUSTER MANAGER - CHYTRÁ FRONTA: PLÁNOVAČ (scheduler.py, 2.19.0)
# ==============================================================================
"""Která úloha půjde na který worker a kdy (2.19.0-dev.3). Čistý Python bez databáze, sítě a knihoven – vstupy skládá smart_queue.py.

Pruh     procesor nebo jedna grafika workeru: {"cap": sloty, "beta": souběh, "run": běžící úlohy, "est": {id: (před, převod, po)}}
         est = jen úlohy, které tam smějí; čas převodu, kdyby úloha běžela sama. n převodů naráz jede každý rychlostí n^-beta.
         old = {id} úloh, které by tam směly bez chytré fronty (nepovinné; jinak ty, které se vejdou do slotů)
         est_old = est bez stropu pro 4K (nepovinné, jen když strop něco vyřadil – po staru strop neplatí)
         run = [(před, převod, po, sloty, příznak)]; příznak -1 = vedle této úlohy se nic nového nespustí.
         flow = úlohy na sebe navazují (nepovinné, 2.20.0-dev.21): „před“ další úlohy proběhne už během předchozího převodu a „po“ nedrží sloty.
                Mění jen časy. Pořadí vychází stejně jako bez něj – když s ním plán počítal, dopadly některé malé fronty hůř
Úloha    {"id", "order" pořadí ve frontě, "arr" kdy vznikla, "wt" sloty, "prio" 1 jako další / 0 / -1 až nakonec, "set" série,
          "due" do kdy má být hotová (nepovinné, 2.20.0-dev.4)}
Cíl      konec celé fronty (2.19.0-dev.6: hlavní), při podobném konci průměrný film: průměr(váha × konec úlohy) + váha konce × konec
         fronty. Váha úlohy roste s čekáním; váha konce je u dlouhé fronty skoro 4, u pár úloh kolem půlky – jinak by krátké filmy
         čekaly na nejpomalejším stroji jen kvůli minutám na konci.
Mez      celá fronta nesmí podle plánu skončit později než po staru (2.19.0-dev.4) – průměrný film dřív za to nestojí. Ani průměrný film
         nemá být hotový později než po staru, i kdyby fronta skončila dřív (FLOW_COST, 2.19.0-dev.6).

Termín   úloha s „due“ jde na řadu tak brzy, aby byla včas i s rezervou na nepřesný odhad, a jinak jako ostatní – dřív, než je potřeba, ostatní
         nepředbíhá. Termín má přednost před mezí. Když se stihnout nedá, bude hotová co nejdřív.

Postup   1. hotové plány: minulý plán s novými úlohami, krátké první, dlouhé první, dlouhé rozdělit a na stroji krátké první;
            k tomu rozdělení po staru, tak jak je a s krátkými první – mez jde díky němu dodržet vždycky
         2. vyhraje nejlepší; úplně nový plán jen tehdy, když je aspoň o 10 % lepší než minulý (o 2 %, když se změnila sestava strojů).
            V náhledu, kdy fronta jede dál po staru, minulý plán zastará, tam nový stačí lepší o 1 %
         3. krátká fronta (do 12 úloh): každou úlohu zkusit na jiném místě, dokud to pomáhá; delší: úlohy ze stroje, který končí poslední,
            zkusit jinde nebo vyměnit (2.19.0-dev.6)
         4. podobně dlouhé úlohy (±30 %) a díly jedné série se vrátí do pořadí fronty
Žádná náhoda: stejný stav dá vždycky stejný plán. Časy jsou v hodinách. Hodnoty níže jsou z přehrání skutečných front (12/2026)."""
import bisect
import math

QUEUE_END_WEIGHT = 4.0     # hodina na konci fronty váží jako čtyři hodiny u průměrného filmu (do dev.5 dvě; osm už konec nezkrátí) …
QUEUE_END_HALF = 25.0      # … při dlouhé frontě; při 25 čekajících úlohách váží polovinu, u kratší fronty ještě míň
AGE_PER_DAY = 0.5          # o kolik za den čekání vzroste váha úlohy
SIMILAR = 0.30             # podobně dlouhé úlohy jdou v pořadí fronty
KEEP_GAIN = 0.10           # o tolik musí být nový plán lepší než minulý …
NEW_LANE_GAIN = 0.02       # … když se nějaký worker zapnul nebo vypnul (jinak by ten, který se vrátil, mohl zůstat bez práce)
PREVIEW_GAIN = 0.01        # … v náhledu (Jen plán) – jen aby se plán nepřeskládával kvůli maličkostem
LATE_H = 0.1               # konec fronty smí být nejvýš o 6 minut za mezí (po staru) …
LATE_STEP, LATE_COST = 1e4, 20.0   # … plán za ní vyhraje, jen když se mez dodržet nedá (přednosti), a pak ten, který ji překročí nejmíň
FLOW_COST = 6.0            # za hodinu, o kterou by byl průměrný film hotový později než po staru: konec fronty se nehoní na úkor všech ostatních (dev.6)
HOLD_H = 1.0               # úloha, která má začít do hodiny, stroj nemění
STICK_H = 2.0              # podobná úloha zůstane na svém stroji, když tím začne nejvýš o 2 h později (a nejvýš o svou délku)
SMALL_QUEUE = 12           # do kolika úloh se zkoušejí všechna jiná místa
MOVE_COST = 1.5            # přesun úlohy na jiný stroj musí přinést aspoň tolikhle průměrných podílů na cíli
IMPROVE_STEPS, IMPROVE_TRIES = 40, 6   # delší fronta: nejvýš tolik přesunů a výměn, z každého kola se přesně spočítá jen několik nejlepších
W_NEXT, W_LAST = 50.0, 0.02    # váha „Jako další“ a „Až nakonec“
DUE_SPARE, DUE_SPARE_MAX = 0.10, 1.5   # rezerva termínu: desetina doby, která do něj zbývá, nejvýš 1,5 h
DUE_STEP, DUE_COST = 3.0, 5e4  # promeškaný termín = 3 h a k tomu každá hodina zpoždění; v plánu váží víc než mez
DUE_TOL = 0.25                 # o kolik hodin smí být součet zpoždění jiný, aby plány byly v termínech stejné
DUE_MOVES = 40                 # kolika promeškaným úlohám nejvýš hledat jiný stroj
NEVER = 1e6
EPS = 1e-12


def due_spare(left: float) -> float:
    """Rezerva termínu, do kterého zbývá left hodin."""
    return min(DUE_SPARE_MAX, DUE_SPARE * max(0.0, left))


def _speeds(beta: float) -> list:
    return [1.0, 1.0] + [n ** -beta for n in range(2, 18)]


class Played(dict):
    """{id: (pruh, začátek, konec)}; end = kdy doběhlo všechno i s úlohami, které na začátku běžely."""
    end = 0.0


class Planner:
    """Pamatuje si minulý plán. plan(teď, pruhy, úlohy, po staru) → ({pruh: [id v pořadí]}, {id: začátek}, {id: konec})"""

    def __init__(self):
        self.prev, self.prev_start = None, {}          # minulý plán a kdy v něm úlohy měly začít (hrubě – podle toho se drží stroj)
        self.begin, self.end = {}, {}                  # přesné začátky a konce posledního plánu
        self.ids, self.limit, self.flow, self.last = [], math.inf, math.inf, 0.0      # last = kdy doběhne všechno i s úlohami, které už běží
        self.due, self.due_w, self.goal = None, 0.0, {}        # termíny s rezervou, váha zpoždění, {úloha: skutečný termín}
        self.solo, self.alone = frozenset(), set()             # úlohy, vedle kterých se kvůli termínu nic nového nespustí (pořadí v ids; id)

    def copy(self):
        """Pro otázku „co kdyby“: plán z kopie původní plánovač nezmění."""
        p = Planner()
        p.prev, p.prev_start = self.prev, self.prev_start
        return p

    # ------------------------------------------------------------------ průběh jednoho pruhu
    def _run(self, L, seq, want=False, begin=None):
        """(součet váha × konec, konec pruhu, {úloha: konec}) při pořadí seq. Úloha začne, až když se vejde do volných slotů; převody,
        které běží naráz, se navzájem zpomalí, kopírování a ukládání procesor nezatěžuje. Do begin zapíše začátky."""
        t, cap, speed, before, enc, after = self.t0, L["cap"], L["speed"], L["before"], L["enc"], L["after"]
        wt, wg, pr, due, solo = self.wt, self.wg, self.pr, self.due, self.solo
        flow, since = L.get("flow"), self.t0                   # since = odkdy se mohla připravovat další úloha
        act = [list(x) for x in L["run"]]
        used = sum(x[3] for x in act)
        alone = any(x[4] == -1 for x in act)
        i, n, total, ends = 0, len(seq), 0.0, ({} if want else None)
        while act or i < n:
            while i < n:
                j = seq[i]
                w = wt[j] if wt[j] < cap else cap              # 4K smí běžet samo i na stroji s méně než 4 sloty
                if act and (used + w > cap or alone):
                    break
                b = before[j]
                if flow:
                    b = max(0.0, b - (t - since))
                    since = t
                act.append([b, enc[j], after[j], w, j])
                used += w
                if begin is not None:
                    begin[j] = t
                if pr[j] > 0 or j in solo:
                    alone = True
                i += 1
            running = 0
            for a in act:
                if a[0] <= EPS and a[1] > EPS:
                    running += 1
            r = speed[running] if running < len(speed) else speed[-1]
            step = 1e18
            for a in act:
                x = a[0] if a[0] > EPS else (a[1] / r if a[1] > EPS else a[2])
                if x < step:
                    step = x
            t += step
            k, freed = 0, False
            for a in act:
                if a[0] > EPS:
                    a[0] -= step
                elif a[1] > EPS:
                    a[1] -= step * r
                    if flow and a[1] <= EPS and a[3]:          # převedeno: ukládání už místo nedrží
                        used -= a[3]
                        a[3], freed = 0, True
                else:
                    a[2] -= step
                if a[0] <= 1e-9 and a[1] <= 1e-9 and a[2] <= 1e-9:
                    used -= a[3]
                    j = a[4]
                    if j is not None and j >= 0:
                        total += wg[j] * t
                        if due and t > due[j]:
                            total += self.due_w * (DUE_STEP + t - due[j])
                        if want:
                            ends[j] = t
                else:
                    act[k] = a
                    k += 1
            if k != len(act) or freed:
                del act[k:]
                if alone:
                    alone = any((x[3] or not flow) and (x[4] == -1 or (x[4] is not None and x[4] >= 0 and (pr[x[4]] > 0 or x[4] in solo))) for x in act)
        return total, t, ends

    def _free(self, L):
        """Kdy se uvolní jednotlivé sloty pruhu (hrubě, podle běžících úloh)."""
        fr = [self.t0] * max(1, L["cap"])
        n = sum(1 for x in L["run"] if x[1] > EPS)
        r = L["speed"][min(n, len(L["speed"]) - 1)] if n else 1.0
        for e, w in sorted((self.t0 + x[0] + (x[1] / r if x[1] > 0 else 0) + x[2], x[3]) for x in L["run"]):
            for k in sorted(range(len(fr)), key=lambda k: fr[k])[:w]:
                fr[k] = e
        return fr

    # ------------------------------------------------------------------ hotové plány
    def _greedy(self, order, fix):
        """Úlohy v daném pořadí, každou tam, kde bude nejdřív hotová. fix = {úloha: pruh}, který se nemění."""
        free = {l: self._free(L) for l, L in self.L.items()}
        seq = {l: [] for l in self.L}
        if fix:
            order = sorted(fix, key=lambda j: self.prev_start.get(self.ids[j], 1e18)) + [j for j in order if j not in fix]
        for j in order:
            best = None
            for l in ((fix[j],) if j in fix else self.fit[j]):
                L, fr = self.L[l], free[l]
                w = min(self.wt[j], L["cap"])
                slots = sorted(range(len(fr)), key=lambda k: fr[k])[:w]
                s = max(fr[k] for k in slots)
                others = sum(1 for k in range(len(fr)) if k not in slots and fr[k] > s + 1e-6)
                n = 1 + (1 if others and w < L["cap"] else 0) if w >= 2 else 1 + min(others, 3)
                e = s + L["before"][j] + L["enc"][j] / L["speed"][min(n, len(L["speed"]) - 1)] + L["after"][j]
                score = (e + 0.1 * (e - s), L["enc"][j])
                if best is None or score < best[0]:
                    best = (score, l, s, e, slots)
            _, l, s, e, slots = best
            for k in slots:
                free[l][k] = e
            seq[l].append((s, j))
        return {l: [j for _, j in sorted(v, key=lambda x: x[0])] for l, v in seq.items()}

    def _from_previous(self, ix, N, dur, order):
        """Minulý plán, nové úlohy na nejlepší místo. None = minulý plán není nebo je nových úloh moc."""
        seq, got = {l: [] for l in self.L}, set()
        for l, q in self.prev.items():
            for v in q:
                i = ix.get(v)
                if l in seq and i is not None and self.pr[i] <= 0 and v not in got and v in self.L[l]["est"]:
                    seq[l].append(i)
                    got.add(v)
        first = sorted((i for i in range(N) if self.pr[i] > 0), key=lambda i: order[i])
        rest = [i for i in range(N) if self.pr[i] <= 0 and self.ids[i] not in got]
        if len(rest) > max(3, N // 3):
            return None
        head = {l: 0 for l in seq}
        for i in first:                                        # Jako další: hned po ostatních přednostních, tam, kde bude hotová nejdřív
            l = min(self.fit[i], key=lambda l: self._run(self.L[l], seq[l][:head[l]] + [i], True)[2][i])
            seq[l].insert(head[l], i)
            head[l] += 1
        for i in sorted(rest, key=lambda i: (-self.pr[i], dur[i])):
            best = None
            for l in self.fit[i]:
                q, now = seq[l], self._run(self.L[l], seq[l])
                n = len(q)
                for p in sorted({max(head[l], p) for p in (0, n // 4, n // 2, 3 * n // 4, n)}):
                    then = self._run(self.L[l], q[:p] + [i] + q[p:])
                    v = (then[0] - now[0]) / N + self.mu * max(0.0, then[1] - self.t0) * 0.02
                    if best is None or v < best[0]:
                        best = (v, l, p)
            seq[best[1]].insert(best[2], i)
        return seq

    def _from_old(self, old, order):
        """Rozdělení, jaké by vyšlo po staru. Úlohy, které by po staru nikdo nevzal, tam, kde nejmíň oddálí konec."""
        seq, rest = {l: [] for l in self.L}, []
        for i, v in enumerate(self.ids):
            x = old.get(v)
            if x and x[0] in self.fit[i]:
                seq[x[0]].append((x[1], order[i], i))
            else:
                rest.append(i)
        seq = {l: [i for _, _, i in sorted(q)] for l, q in seq.items()}
        for i in sorted(rest, key=lambda i: (self.dur[i], order[i])):
            seq[min(self.fit[i], key=lambda l: self._run(self.L[l], seq[l] + [i])[1])].append(i)
        return seq

    # ------------------------------------------------------------------ termíny (Hotovo do)
    def _late(self, seq) -> float:
        """O kolik plán promešká termíny (DUE_STEP za úlohu a hodiny zpoždění); 0 = všechny stihne."""
        out = 0.0
        for l, q in seq.items() if self.due else ():
            if any(self.due[i] < math.inf for i in q):
                ends = self._run(self.L[l], q, True)[2]
                out += sum(DUE_STEP + ends[i] - self.due[i] for i in q if ends[i] > self.due[i])
        return out

    def _due_lane(self, l, q):
        """Pořadí na pruhu: úlohy s termínem jdou před ostatní teprve, když by to jinak nestihly (hrubý průběh podle volných slotů)."""
        head, rest = [i for i in q if self.pr[i] > 0], [i for i in q if self.pr[i] <= 0]
        todo = sorted((i for i in rest if self.due[i] < math.inf), key=lambda i: (self.due[i], self.order[i]))
        if not todo:
            return q
        L, fr = self.L[l], sorted(self._free(self.L[l]))
        if any(x[4] == -1 for x in L["run"]):
            fr = [fr[-1]] * len(fr)
        cost = {}                                              # úloha → (sloty, jak dlouho tu bude, když pojede plný počet převodů naráz)
        for i in q:
            w = L["cap"] if i in self.solo else min(self.wt[i], L["cap"])
            cost[i] = (w, L["before"][i] + L["enc"][i] / L["speed"][min(L["cap"] // w, len(L["speed"]) - 1)] + L["after"][i])

        def put(fr, i):
            w, d = cost[i]
            e = fr[w - 1] + d
            return sorted(fr[w:] + [e] * w), e

        def late(fr):
            x = 0.0
            for i in todo:
                fr, e = put(fr, i)
                if e > self.due[i]:
                    x += DUE_STEP + e - self.due[i]
            return x
        for i in head:
            fr = put(fr, i)[0]
        now = late(fr)
        while todo:
            i = rest[0]
            after = put(fr, i)[0]
            then = late(after) if i not in todo else 0.0
            if i in todo or then > now + 1e-6:                 # kdyby šla napřed tahle, termín by se nestihl
                i = todo.pop(0)
                fr = put(fr, i)[0]
                now = late(fr)
            else:
                fr, now = after, then
            rest.remove(i)
            head.append(i)
        return head + rest

    def _with_due(self, seq):
        """Plán, který stihne co nejvíc termínů: nejdřív jiné pořadí na stroji, potom jiný stroj, nakonec stroj jen pro sebe (solo)."""
        self.solo = set()
        seq = {l: self._due_lane(l, q) for l, q in seq.items()}
        val = {l: self._run(self.L[l], q)[:2] for l, q in seq.items()}
        cur, late = self._cost(sum(v[0] for v in val.values()), max(v[1] for v in val.values())), []
        for l, q in seq.items():
            if any(self.due[i] < math.inf for i in q):
                ends = self._run(self.L[l], q, True)[2]
                late += [(self.due[i], self.order[i], i) for i in q if ends[i] > self.due[i]]
        for _d, _o, i in sorted(late)[:DUE_MOVES]:
            a = next(l for l, q in seq.items() if i in q)
            if self._run(self.L[a], seq[a], True)[2][i] <= self.due[i]:      # mezitím to vyřešil přesun jiné úlohy
                continue
            qa, best = self._due_lane(a, [x for x in seq[a] if x != i]), None
            va = self._run(self.L[a], qa)[:2]
            for alone in (False, True):
                if alone:
                    self.solo.add(i)
                for l in self.fit[i]:
                    if l == a and not alone:
                        continue
                    qb = self._due_lane(l, (seq[l] if l != a else qa) + [i])
                    vb = self._run(self.L[l], qb)[:2]
                    rest = [v for m, v in val.items() if m not in (a, l)] + ([va] if l != a else [])
                    c = self._cost(sum(v[0] for v in rest) + vb[0], max([v[1] for v in rest] + [vb[1]]))
                    if c < cur - 1e-6 and (best is None or c < best[0]):
                        best = (c, l, qb, vb, alone)
                if best and self._run(self.L[best[1]], best[2], True)[2][i] <= self.due[i]:
                    break
            if not best or not best[4]:
                self.solo.discard(i)
            if best:
                cur, l = best[0], best[1]
                seq[a], val[a] = qa, va
                seq[l], val[l] = best[2], best[3]
        return seq

    # ------------------------------------------------------------------ úpravy vítězného plánu
    def _improve_small(self, seq, val, cur, held, was, extra):
        """Krátká fronta: vždycky ten jeden přesun, který pomůže nejvíc (nejvýš 12×). Přednost ze Zařazení ve frontě zůstává: před „Jako další“ se
        nic nedá, za „Až nakonec“ taky ne."""
        lanes = list(self.L)
        for _ in range(12):
            best = None
            for l1 in lanes:
                for p1, i in enumerate(seq[l1]):
                    if i in held:
                        continue
                    z1 = seq[l1][:p1] + seq[l1][p1 + 1:]
                    v1 = self._run(self.L[l1], z1)[:2]
                    for l2 in self.fit[i]:
                        q = z1 if l2 == l1 else seq[l2]
                        for p2 in range(sum(self.pr[j] > self.pr[i] for j in q), sum(self.pr[j] >= self.pr[i] for j in q) + 1):
                            if l2 == l1 and p2 == p1:
                                continue
                            v2 = self._run(self.L[l2], q[:p2] + [i] + q[p2:])[:2]
                            s = last = 0.0
                            for l in lanes:
                                x = v2 if l == l2 else (v1 if l == l1 else val[l])
                                s += x[0]
                                if x[1] > last:
                                    last = x[1]
                            c = self._cost(s, last) + (extra if l2 != l1 and was.get(i) == l1 else 0.0)
                            if c < cur - 1e-6 and (best is None or c < best[0] - 1e-9):
                                best = (c, l1, p1, l2, p2, i)
            if best is None:
                break
            _, l1, p1, l2, p2, i = best
            seq[l1] = seq[l1][:p1] + seq[l1][p1 + 1:]
            seq[l2] = seq[l2][:p2] + [i] + seq[l2][p2:]
            val[l1], val[l2] = self._run(self.L[l1], seq[l1])[:2], self._run(self.L[l2], seq[l2])[:2]
            cur = self._cost(sum(v[0] for v in val.values()), max(v[1] for v in val.values()))

    def _improve_end(self, seq, val, cur, held, was, extra, key):
        """Delší fronta (2.19.0-dev.6): z pruhu, který končí poslední, přesune úlohu jinam nebo ji vymění za jinou, dokud to celku pomáhá.
        Které výměny za to stojí, řekne rychlý odhad (kolik času úloha na pruhu zabere); dobrý pokus se spočítá přesně."""
        n_of = {(l, w): max(1, L["cap"] // w) for l, L in self.L.items() for w in set(self.wt)}
        load = {l: [(L["before"][i] + L["enc"][i] / L["speed"][min(n_of[l, w], len(L["speed"]) - 1)] + L["after"][i]) / n_of[l, w] for i, w in enumerate(self.wt)]
                for l, L in self.L.items()}
        place = lambda q, i: next((p for p, j in enumerate(q) if key(j) > key(i)), len(q))  # noqa: E731
        free = lambda i: i not in held and self.pr[i] <= 0  # noqa: E731
        moved = lambda i, l: extra if was.get(i, l) != l else 0.0  # noqa: E731
        for _ in range(IMPROVE_STEPS):
            a = max(seq, key=lambda l: val[l][1])
            tries, last = [], val[a][1]
            for l in seq:
                if l == a:
                    continue
                rest = max([val[m][1] for m in seq if m not in (a, l)] or [0.0])
                for i in seq[a]:
                    if not free(i) or l not in self.fit[i]:
                        continue
                    ea, eb = last - load[a][i], val[l][1] + load[l][i]
                    if max(ea, eb, rest) < last - 1e-3:
                        tries.append((max(ea, eb, rest), ea + eb, i, l, None))
                    for j in seq[l]:
                        if free(j) and a in self.fit[j]:
                            top = max(ea + load[a][j], eb - load[l][j], rest)
                            if top < last - 1e-3:
                                tries.append((top, ea + load[a][j] + eb - load[l][j], i, l, j))
            best = None
            for _t, _s, i, l, j in sorted(tries, key=lambda x: (round(x[0], 2), x[1], x[2]))[:IMPROVE_TRIES]:
                qa, qb = [x for x in seq[a] if x != i], [x for x in seq[l] if x != j]
                if j is not None:
                    qa.insert(place(qa, j), j)
                qb.insert(place(qb, i), i)
                va, vb = self._run(self.L[a], qa)[:2], self._run(self.L[l], qb)[:2]
                c = self._cost(sum(v[0] for m, v in val.items() if m not in (a, l)) + va[0] + vb[0], max([v[1] for m, v in val.items() if m not in (a, l)] + [va[1], vb[1]]))
                c += moved(i, l) - moved(i, a) + ((moved(j, a) - moved(j, l)) if j is not None else 0.0)
                if c < cur - 1e-6 and (best is None or c < best[0]):
                    best = (c, l, qa, qb, va, vb)
            if best is None:
                return
            _, l, seq[a], seq[l], val[a], val[l] = best
            cur = self._cost(sum(v[0] for v in val.values()), max(v[1] for v in val.values()))       # bez přirážky za přesun, ta patřila jen k tomuto kroku

    def _queue_order(self, seq, group, order):
        """Podobné úlohy v pořadí fronty (_swap), jen když se tím neoddálí konec fronty; jinak po skupinách a co zbude, aspoň v rámci
        jednoho stroje (podobná je i úloha o 30 % delší – prohodit ji na pomalejší stroj může stát hodiny, 2.19.0-dev.4)."""
        late = self._late(seq)

        def last(q):
            return max(self._run(self.L[l], x)[1] for l, x in q.items()) if not self.due or self._late(q) <= late + 1e-6 else math.inf
        whole, end = self._swap(seq, group, order), last(seq)
        top = max(end, min(end, self.limit) + LATE_H)
        if last(whole) <= top:
            return whole
        for g in sorted(set(group), key=str):
            part = self._swap(seq, group, order, g)
            if last(part) <= top:
                seq = part
        part = self._swap(seq, {i: (*group[i], l) for l, q in seq.items() for i in q}, order)
        return part if last(part) <= top else seq

    def _swap(self, seq, group, order, only=None):
        """Podobné úlohy (délka, sloty, kam smějí) si v plánu nechají svá místa, ale obsadí je v pořadí fronty. only = jen tahle skupina."""
        out = {l: list(q) for l, q in seq.items()}
        st, G = self._starts(seq), {}
        for l, q in seq.items():
            for p, i in enumerate(q):
                G.setdefault(group[i], []).append((st[i], l, p))
        old = {v: l for l, q in (self.prev or {}).items() for v in q}
        for g, places in G.items():
            if len(places) < 2 or g[2] > 0 or only not in (None, g):
                continue
            places.sort()
            for i in sorted((seq[l][p] for _, l, p in places), key=lambda i: order[i]):
                first, was, k = places[0][0], old.get(self.ids[i]), 0
                if was is not None and places[0][1] != was:       # radši na stejný stroj jako minule, když tím začne jen o chvíli později
                    k = next((n for n, x in enumerate(places[:12]) if x[1] == was and x[0] <= first + min(STICK_H, self.dur[i])), 0)
                l, p = places.pop(k)[1:]
                out[l][p] = i
        return out

    def _starts(self, seq):
        o = {}
        for l, q in seq.items():
            L, ends = self.L[l], self._run(self.L[l], q, True)[2]
            for i in q:
                o[i] = max(self.t0, ends[i] - (L["before"][i] + L["enc"][i] * (1.25 if L["cap"] > self.wt[i] else 1.0) + L["after"][i]))
        return o

    def _cost(self, total, last, limit=True):
        """Cena plánu; limit=False = bez přirážky za mez (na poměřování, o kolik má být nový plán lepší)."""
        late, flow = last - self.limit - LATE_H if limit else 0.0, total / len(self.ids)
        return flow + FLOW_COST * max(0.0, flow - self.flow) + self.mu * last + (LATE_STEP + LATE_COST * late if late > 0 else 0.0)

    # ------------------------------------------------------------------ hlavní funkce
    def plan(self, t0, lanes, jobs, old=None, follow=True):
        """old = jak by to dopadlo po staru (replay bez plánovače): konec fronty nebude později. follow = podle plánu se opravdu rozděluje."""
        self.t0 = t0
        jobs = [j for j in jobs if any(j["id"] in L["est"] for L in lanes.values())]
        N = len(jobs)
        if not N:
            self.prev, self.ids, self.begin, self.end, self.goal, self.solo, self.alone = {}, [], {}, {}, {}, frozenset(), set()
            self.last = max([t0] + [lane_end(t0, L) for L in lanes.values()])
            return {}, {}, {}
        ids = self.ids = [j["id"] for j in jobs]
        self.mu = QUEUE_END_WEIGHT * N / (N + QUEUE_END_HALF)
        ix = {v: i for i, v in enumerate(ids)}
        order = self.order = [j["order"] for j in jobs]
        self.wt, self.pr = [j["wt"] for j in jobs], [j.get("prio", 0) for j in jobs]
        # váhy: běžná úloha v průměru 1, starší víc
        wg = [1 + AGE_PER_DAY * max(0.0, t0 - j["arr"]) / 24 for j in jobs]
        plain = [w for w, p in zip(wg, self.pr) if p == 0] or [1.0]
        k = len(plain) / sum(plain)
        self.wg = [W_NEXT if p > 0 else (W_LAST if p < 0 else w * k) for w, p in zip(wg, self.pr)]
        # termíny s rezervou; u úloh s předností ze Zařazení ve frontě neplatí
        due = [math.inf if j.get("due") is None or p else max(t0, j["due"] - due_spare(j["due"] - t0)) for j, p in zip(jobs, self.pr)]
        self.due, self.due_w = due if min(due) < math.inf else None, DUE_COST * N
        self.goal, self.solo = {j["id"]: j["due"] for j, d in zip(jobs, due) if d < math.inf}, frozenset()
        self.L = {}
        for name, x in lanes.items():
            before, enc, after = [0.0] * N, [NEVER] * N, [0.0] * N
            for v, (a, c, b) in x["est"].items():
                if v in ix:
                    before[ix[v]], enc[ix[v]], after[ix[v]] = a, c, b
            self.L[name] = dict(cap=x["cap"], speed=_speeds(x["beta"]), run=x["run"], before=before, enc=enc, after=after, est=x["est"])
        self.fit = [[l for l in lanes if v in lanes[l]["est"]] for v in ids]
        dur = [min(self.L[l]["before"][i] + self.L[l]["enc"][i] + self.L[l]["after"][i] for l in self.fit[i]) for i in range(N)]
        self.dur = dur
        size = lambda x: round(math.log(max(1e-6, x)) / SIMILAR)       # stejné číslo = podobně dlouhé  # noqa: E731
        group = [(j.get("set") or size(dur[i]), self.wt[i], self.pr[i], tuple(self.fit[i]), due[i]) for i, j in enumerate(jobs)]
        whole = bool(old) and all(v in old for v in ix)                 # po staru by některou úlohu nikdo nevzal: není s čím poměřovat (2.20.0-dev.16)
        self.limit = old.end if whole else math.inf
        self.flow = sum(self.wg[ix[v]] * x[2] for v, x in old.items() if v in ix) / N if whole else math.inf

        kept = self._from_previous(ix, N, dur, order) if self.prev else None
        was = {i: l for l, q in kept.items() for i in q} if kept else {}
        # úlohy, které mají začít do hodiny, zůstanou na svém stroji
        held = {}
        if was and follow:
            for l, q in self.prev.items():
                for v in q[:2]:
                    i = ix.get(v)
                    if i is not None and l in self.L and not self.pr[i] and self.prev_start.get(v, 1e18) <= t0 + HOLD_H:
                        held[i] = l
        fix = {i: l for i, l in held.items() if l in self.fit[i]} if not any(p > 0 for p in self.pr) else {}
        short = sorted(range(N), key=lambda i: (-self.pr[i], size(dur[i]), order[i]))
        longest = sorted(range(N), key=lambda i: (-self.pr[i], -dur[i], order[i]))
        by_long = self._greedy(longest, fix)
        plans = ([kept] if kept else []) + [
            self._greedy(short, fix), by_long,
            {l: sorted(q, key=lambda i: (-self.pr[i], i not in fix, size(self.L[l]["enc"][i]), order[i])) for l, q in by_long.items()}]
        if old:
            by_old = self._from_old(old, order)
            plans += [{l: sorted(q, key=lambda i: -self.pr[i]) for l, q in by_old.items()},
                      {l: sorted(q, key=lambda i: (-self.pr[i], size(self.L[l]["enc"][i]), order[i])) for l, q in by_old.items()}]
        base, best = t0 * (sum(self.wg) / N + self.mu), None            # cena, kdyby bylo všechno hotové hned (přednost má jinou váhu než 1)
        gain = PREVIEW_GAIN if not follow else (KEEP_GAIN if set(self.prev or ()) == set(self.L) else NEW_LANE_GAIN)
        for c, seq in enumerate(plans):
            late, self.solo = 0.0, frozenset()
            if self.due:
                if best and best[4] <= 0:                      # nejlepší plán termíny stihne: jiný se kvůli nim upravuje, jen když je i bez nich lepší
                    val = [self._run(self.L[l], q)[:2] for l, q in seq.items()]
                    if self._cost(sum(v[0] for v in val) - self.due_w * self._late(seq), max(v[1] for v in val)) >= best[0]:
                        continue
                seq = self._with_due(seq)
                late = self._late(seq)
            val = {l: self._run(self.L[l], seq[l])[:2] for l in self.L}
            total, last = sum(v[0] for v in val.values()) - self.due_w * late, max(v[1] for v in val.values())      # zpoždění termínů zvlášť
            cost = self._cost(total, last)
            if best is None or late < best[4] - DUE_TOL or late <= best[4] + DUE_TOL and cost < best[0] - (gain * (best[6] - base) if (was and best[3] == 0) else 1e-9):
                best = (cost, seq, val, c, late, self.solo, self._cost(total, last, False))
        cost, seq, val, _, late, self.solo, plain_cost = best
        seq = {l: list(q) for l, q in seq.items()}
        extra = MOVE_COST * max(1e-9, plain_cost - base) / N if was else 0.0
        if late:
            cost = self._cost(sum(v[0] for v in val.values()), max(v[1] for v in val.values()))
        if N <= SMALL_QUEUE:
            self._improve_small(seq, val, cost, held, was, extra)
        else:
            self._improve_end(seq, val, cost, held, was, extra, lambda i: (-self.pr[i], size(dur[i]), order[i]))
        if self.due and self._late(seq) > 0:
            seq = self._with_due(seq)
        seq = {l: sorted(q, key=lambda i: -self.pr[i]) for l, q in self._queue_order(seq, group, order).items()}      # přednost první, „Až nakonec“ poslední
        st = self._starts(seq)
        self.alone = {ids[i] for i in self.solo}
        self.prev = {l: [ids[i] for i in q] for l, q in seq.items()}
        self.prev_start = {ids[i]: s for i, s in st.items()}
        self.begin, self.end, self.last = {}, {}, t0
        for l, q in seq.items():
            b = {}
            self.L[l]["flow"] = bool(lanes[l].get("flow"))          # navazování jen zkrátí časy; na pořadí nemá vliv, ať nemůže nic zhoršit
            _, last, ends = self._run(self.L[l], q, True, b)
            self.last = max(self.last, last)
            for i, e in ends.items():
                self.begin[ids[i]], self.end[ids[i]] = b[i], e
        return self.prev, self.begin, self.end

    # ------------------------------------------------------------------ proč zrovna tam a tehdy
    def reasons(self) -> dict:
        """K poslednímu plánu: {id: (důvod, pruh, čas)}. Důvody: next / last = přednost z fronty; only = smí jen tam; wait = počká na lepší
        stroj, na volném pruhu by byla hotová až v čas; due / late = má termín a stihne ho / nestihne (čas = termín); slow = dlouhá úloha na pomalejším stroji, rychlejší mezitím stihnou víc
        krátkých; short = kratší, jde před delší; long = delší, pustí před sebe kratší. Úloha bez zvláštního důvodu v něm není."""
        if not self.ids:
            return {}
        out, free = {}, {l: min(self._free(L)) for l, L in self.L.items()}
        where = {v: l for l, q in (self.prev or {}).items() for v in q}
        # kdo v plánu předbíhá delší úlohy, které jsou ve frontě před ním, a kdo pouští kratší, které jsou za ním (na stroji, kam smí i delší)
        row, ahead, behind = sorted(range(len(self.ids)), key=lambda i: self.order[i]), set(), set()
        when = [self.begin[v] for v in self.ids]
        for n, i in enumerate(row):
            for k in row[max(0, n - 60):n]:
                if when[k] > when[i] + 1e-6 and self.dur[k] > 1.3 * self.dur[i] and where[self.ids[i]] in self.fit[k]:
                    ahead.add(i)
                    behind.add(k)
        for i, v in enumerate(self.ids):
            l, s, e = where[v], self.begin[v], self.end[v]
            if self.pr[i]:
                out[v] = ("next" if self.pr[i] > 0 else "last", l, 0.0)
                continue
            if v in self.goal:
                out[v] = ("due" if e <= self.goal[v] else "late", l, self.goal[v])
                continue
            if len(self.fit[i]) == 1:
                if len(self.L) > 1:
                    out[v] = ("only", l, 0.0)
                continue
            mine = self.L[l]["before"][i] + self.L[l]["enc"][i] + self.L[l]["after"][i]
            if mine > 1.5 * self.dur[i] and s < self.t0 + 1.0:
                out[v] = ("slow", l, 0.0)
                continue
            if s > self.t0 + 1 / 6:                            # čeká, i když jiný stroj, kam smí, je volný hned
                alt = [(free[m] + self.L[m]["before"][i] + self.L[m]["enc"][i] + self.L[m]["after"][i], m) for m in self.fit[i]
                       if m != l and free[m] <= self.t0 + 1 / 6 and not self.prev.get(m)]
                if alt and min(alt)[0] > e + 1 / 6:
                    out[v] = ("wait", min(alt)[1], min(alt)[0])
                    continue
            if i in ahead:
                out[v] = ("short", l, 0.0)
            elif i in behind:
                out[v] = ("long", l, 0.0)
        return out


def old_lanes(lanes: dict, jobs: list) -> dict:
    """Pruhy, jak fungují bez chytré fronty: platí Rozlišení workerů („old“), 4K na stroj s méně sloty nesmí, přednosti ze Zařazení
    ve frontě nic neznamenají a úlohy na sebe nenavazují."""
    wt = {j["id"]: j["wt"] for j in jobs}
    return {l: dict(L, flow=False, est={v: e for v, e in (L.get("est_old") or L["est"]).items() if wt.get(v, 99) <= L["cap"] and (L.get("old") is None or v in L["old"])},
                    run=[(*x[:4], None) for x in L["run"]]) for l, L in lanes.items()}


def old_way(t0: float, lanes: dict, jobs: list, first4k=()) -> Played:
    """Jak by čekající úlohy dopadly odteď po staru."""
    return replay(t0, old_lanes(lanes, jobs), [dict(j, prio=0, arr=t0) for j in jobs], first4k=first4k)


def lane_end(t0: float, lane: dict) -> float:
    """Kdy doběhnou úlohy, které na pruhu běží."""
    p = Planner()
    p.t0, p.wt, p.wg, p.pr = t0, [], [], []
    return p._run(dict(lane, speed=_speeds(lane["beta"]), before=[], enc=[], after=[]), [])[1]


# ==============================================================================
# PŘEHRÁNÍ FRONTY – jak dopadne po staru (kdo se zeptá dřív) a jak podle plánu
# ==============================================================================
def replay(t0, lanes, jobs, planner=None, first4k=(), horizon=20000.0) -> Played:
    """Přehraje frontu. Bez planneru platí pravidla bez chytré fronty: volný pruh vezme první úlohu
    ve frontě, která tam smí a vejde se; first4k = pruhy s Upřednostnit 4K. S plannerem se po každé změně spočítá nový plán.
    Pruh smí mít navíc "true" {id: (před, převod, po)} = jak dlouho to opravdu trvalo (est vidí jen planner) a "on" [(od, do)] = kdy
    je worker zapnutý; když se vypne, jeho úlohy se vrátí do fronty a začnou znovu (jako po výpadku workeru). Úloha s "arr" > t0
    přibude až v té chvíli."""
    L, out, by = {}, {}, {j["id"]: j for j in jobs}
    for name, x in lanes.items():
        L[name] = dict(cap=x["cap"], speed=_speeds(x["beta"]), beta=x["beta"], est=x["est"], true=x.get("true") or x["est"], on=x.get("on"), old=x.get("old"), est_old=x.get("est_old"),
                       flow=bool(x.get("flow")), since=t0,
                       act=[[a, c, b, w, None, f] for a, c, b, w, f in x["run"]], todo={})
    names, t = sorted(L, key=str), t0
    is_on = lambda x, t: x["on"] is None or any(a <= t < b for a, b in x["on"])  # noqa: E731
    arrivals = sorted((max(t0, j["arr"]), j["order"], j["id"]) for j in jobs)
    edges = sorted({e for x in L.values() for w in (x["on"] or ()) for e in w if e > t0})
    waiting = set()

    def add(v):
        waiting.add(v)
        for x in L.values():
            if v in x["est"]:
                bisect.insort(x["todo"].setdefault(by[v]["wt"], []), (by[v]["order"], v))

    def head(x, free, only=None):
        """První čekající úloha ve frontě, která smí na pruh a zabere nejvýš free slotů."""
        best = None
        for wt, q in x["todo"].items():
            if wt > free or (only and wt != only):
                continue
            while q and q[0][1] not in waiting:
                q.pop(0)
            if q and (best is None or q[0] < best):
                best = q[0]
        return best and best[1]

    def start(name, v):
        x, w = L[name], by[v]["wt"]
        a, c, b = x["true"][v]
        if x["flow"]:
            a, x["since"] = max(0.0, a - (t - x["since"])), t
        x["act"].append([a, c, b, min(w, x["cap"]), v, -1 if planner and (by[v].get("prio", 0) > 0 or v in planner.alone) else None])
        waiting.discard(v)
        out[v] = [name, t, None]

    def give():
        if not waiting:
            return
        on = [n for n in names if is_on(L[n], t)]
        if planner is not None:
            snap, act = {}, {n: L[n]["act"] for n in on}
            for n in on:
                x = L[n]
                snap[n] = dict(cap=x["cap"], beta=x["beta"], old=x["old"], flow=x["flow"], est={v: x["est"][v] for v in waiting if v in x["est"]},
                               run=[(a[0], a[1], max(a[2], 1e-6), a[3], a[5]) for a in act[n]], **({"est_old": {v: x["est_old"][v] for v in waiting if v in x["est_old"]}} if x["est_old"] else {}))
            todo = [by[v] for v in sorted(waiting, key=lambda v: (by[v]["order"], v))]
            seq = planner.plan(t, snap, todo, old_way(t, snap, todo, first4k))[0]
            for n, q in seq.items():
                x = L[n]
                for v in q:
                    if x["act"] and (sum(a[3] for a in x["act"]) + min(by[v]["wt"], x["cap"]) > x["cap"] or any(a[5] == -1 for a in x["act"])):
                        break
                    start(n, v)
            return
        again = True
        while again and waiting:                               # každý worker dostane úlohu, pak se ptají znovu
            again = False
            for n in on:
                x = L[n]
                free = x["cap"] - sum(a[3] for a in x["act"])
                if free <= 0:
                    continue
                v4 = head(x, 4, 4) if n in first4k else None
                v = v4 if v4 is not None and free >= 4 else (None if v4 is not None else head(x, free))
                if v is not None:
                    start(n, v)
                    again = True

    def drop():
        for x in L.values():
            if x["act"] and not is_on(x, t):
                for a in [a for a in x["act"] if a[4] is not None]:
                    x["act"].remove(a)
                    out.pop(a[4], None)
                    add(a[4])

    while True:
        while arrivals and arrivals[0][0] <= t + 1e-9:
            add(arrivals.pop(0)[2])
        drop()
        give()
        step = min([arrivals[0][0] - t] if arrivals else [1e18])
        while edges and edges[0] <= t + 1e-9:
            edges.pop(0)
        if edges and (waiting or any(x["act"] for x in L.values())):
            step = min(step, edges[0] - t)
        live = []
        for x in L.values():
            if not x["act"] or not is_on(x, t):
                continue
            r = x["speed"][min(sum(1 for a in x["act"] if a[0] <= EPS and a[1] > EPS), len(x["speed"]) - 1)]
            live.append((x, r))
            for a in x["act"]:
                step = min(step, a[0] if a[0] > EPS else (a[1] / r if a[1] > EPS else a[2]))
        if step > 1e17 or t + step > t0 + horizon:
            break
        t += step
        for x, r in live:
            for a in x["act"]:
                if a[0] > EPS:
                    a[0] -= step
                elif a[1] > EPS:
                    a[1] -= step * r
                    if x["flow"] and a[1] <= EPS:
                        a[3], a[5] = 0, None
                else:
                    a[2] -= step
                if max(a[:3]) <= 1e-9 and a[4] is not None:
                    out[a[4]][2] = t
            x["act"] = [a for a in x["act"] if max(a[:3]) > 1e-9]
    res = Played({v: tuple(x) for v, x in out.items() if x[2] is not None})
    res.end = t
    return res
