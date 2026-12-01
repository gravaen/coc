"""Aide à la décision pour le staff, postée sur Discord (salon staff).

Lancé par .github/workflows/site.yml juste après clan.py. Ne fait rien si le secret
DISCORD_STAFF_WEBHOOK n'existe pas.

1. Bilan de guerre : dès qu'une guerre (classique ou de Ligue de clans) est terminée,
   un message avec le résultat, les meilleurs attaquants, les attaques oubliées ou ratées
   et une suggestion pour la prochaine guerre.
   Rappel à 6 h de la fin de chaque guerre (#général) : qui n'a pas encore attaqué.
   Nouvel arrivant (salon staff) : analyse façon candidature express + action conseillée ; rien si le joueur est déjà connu.
2. Activité (façon ClashPerk) : à chaque passage, les compteurs de chaque membre sont relus ;
   dès que l'un bouge, le joueur était en ligne. Chaque lundi soir : « vu il y a… »,
   score d'activité sur 7 jours, inactifs et peu actifs en premier, suggestion selon le grade.

Mémoire d'un passage à l'autre : data/staff.json (publié avec le site, relu au passage suivant).
"""
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

CLANS = (("Clan principal", "#2C0CVRCPV"), ("Clan secondaire", "#2J0UPJVQJ"), ("Troisième clan", "#2C09JVY2J"))
API = os.environ.get("COC_API_BASE", "https://cocproxy.royaleapi.dev/v1")
PAGES = os.environ.get("PAGES_URL", "https://gravaen.pages.dev/")
HOOK = os.environ.get("DISCORD_STAFF_WEBHOOK", "").strip()
# salon général : bilans de guerre et meilleurs joueurs (à défaut, salon staff)
GEN = os.environ.get("DISCORD_GENERAL_WEBHOOK", "").strip() or HOOK
NOW = datetime.datetime.now(datetime.timezone.utc)
NOM = {"#2C0CVRCPV": "Gravaen 1", "#2J0UPJVQJ": "Gravaen 2", "#2C09JVY2J": "Gravaen 3"}
DIAG = {}   # scores diagnostic des membres, par tag de clan (rempli par track)
ROLE = {"member": "Membre", "admin": "Aîné", "coLeader": "Adjoint", "leader": "Chef"}


def api(path):
    req = urllib.request.Request(API + path, headers={"Authorization": "Bearer " + os.environ["COC_TOKEN"], "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


_CWL = {}   # guerres de Ligue de clans déjà lues pendant ce passage (bilans et rappels lisent les mêmes)


def api_or_none(path):
    if path.startswith("/clanwarleagues/wars/") and path in _CWL:
        return _CWL[path]
    try:
        r = api(path)
        if path.startswith("/clanwarleagues/wars/"):
            _CWL[path] = r
        return r
    except Exception as e:
        print(f"  {path} : {e}", file=sys.stderr)
        return None


def q(tag):
    return urllib.parse.quote(tag)


def ts(t):
    """20261112T180000.000Z -> datetime"""
    return datetime.datetime.strptime(t[:15], "%Y%m%dT%H%M%S").replace(tzinfo=datetime.timezone.utc)


def post(msg, hook=None):
    req = urllib.request.Request(hook or HOOK, data=json.dumps(msg).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "DiscordBot (gravaen, 1)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def cut(lines, empty="Aucun"):
    """Liste en texte, sans dépasser la limite d'un champ Discord."""
    out, n = [], 0
    for i, line in enumerate(lines):
        if n + len(line) + 1 > 980:
            out.append(f"… et {len(lines) - i} autres")
            break
        out.append(line)
        n += len(line) + 1
    return "\n".join(out) or empty


UA = "Mozilla/5.0 (compatible; GravaenBot/1.0; +https://gravaen.pages.dev)"


def fetch_pages(name):
    """Relit un fichier publié avec le site. Sans identification, Cloudflare répond 403 (la mémoire était perdue à chaque passage)."""
    req = urllib.request.Request(PAGES + "data/" + name + "?ts=" + str(int(NOW.timestamp())), headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=20)


def load_state():
    try:
        with fetch_pages("staff.json") as r:
            return json.loads(r.read().decode())
    except Exception as e:
        print(f"  staff.json précédent introuvable : {e}", file=sys.stderr)
        return {}


# ---------------------------------------------------------------------------
# 1. Bilan de guerre
# ---------------------------------------------------------------------------
def hero_sum(tag, cache):
    """Somme des niveaux des héros du village principal (profil actuel du joueur)."""
    if tag not in cache:
        p = api_or_none(f"/players/{q(tag)}") or {}
        cache[tag] = sum(h.get("level", 0) for h in p.get("heroes") or [] if h.get("village") == "home")
    return cache[tag]


def difficulty(atk_th, def_th, atk_h, def_h):
    """Coefficient de difficulté : HDV adverse comparé au sien, puis héros adverses comparés aux siens."""
    d = (def_th or 0) - (atk_th or 0)
    f = 1.25 if d == 1 else 1.5 if d >= 2 else 1.0 if d == 0 else 0.75 if d == -1 else 0.5
    if atk_h and def_h:
        f *= max(0.7, min(1.3, def_h / atk_h))
    return f


def war_report(war, our_tag, clan_label, kind):
    """Deux messages : version courte pour #général, version complète pour le salon staff."""
    us, them = war["clan"], war["opponent"]
    if us.get("tag") != our_tag:
        us, them = them, us
    clan_label = NOM.get(our_tag, clan_label)
    per = war.get("attacksPerMember") or 1
    foes = {m["tag"]: m for m in them.get("members") or []}
    foe_th = {t: m.get("townhallLevel", 0) for t, m in foes.items()}
    s1, s2 = us.get("stars", 0), them.get("stars", 0)
    d1, d2 = us.get("destructionPercentage", 0), them.get("destructionPercentage", 0)
    if (s1, d1) > (s2, d2):
        title, color = "✅ Victoire", 0x2F8F55
    elif (s1, d1) < (s2, d2):
        title, color = "❌ Défaite", 0xC8412F
    else:
        title, color = "🤝 Égalité", 0xE08A1E

    # étoiles nouvelles : on rejoue nos attaques dans l'ordre, base par base
    allatk = sorted([(a, m) for m in us.get("members") or [] for a in m.get("attacks") or []], key=lambda x: x[0].get("order", 0))
    best, new = {}, {}
    for a, m in allatk:
        d = a.get("defenderTag")
        new[id(a)] = max(0, a.get("stars", 0) - best.get(d, 0))
        best[d] = max(best.get(d, 0), a.get("stars", 0))

    heroes = {}
    rows = []
    for m in us.get("members") or []:
        atks = m.get("attacks") or []
        th = m.get("townhallLevel", 0)
        pts, top_atk = 0.0, None
        for a in atks:
            f = foes.get(a.get("defenderTag"), {})
            ah, dh = hero_sum(m["tag"], heroes), hero_sum(a.get("defenderTag"), heroes)
            sc = new[id(a)] * difficulty(th, f.get("townhallLevel"), ah, dh)
            pts += sc
            det = {"pts": sc, "stars": a.get("stars", 0), "dest": a.get("destructionPercentage", 0),
                   "foe": f.get("name", "?"), "fth": f.get("townhallLevel", "?"), "fh": dh, "h": ah}
            if top_atk is None or (det["pts"], det["dest"]) > (top_atk["pts"], top_atk["dest"]):
                top_atk = det
        bad = [a for a in atks if a.get("stars", 0) <= 1 and foe_th.get(a.get("defenderTag"), 99) <= th]
        rows.append({"n": m.get("name"), "th": th, "pts": pts, "used": len(atks), "missed": per - len(atks),
                     "bad": len(bad), "avg": (sum(a.get("destructionPercentage", 0) for a in atks) / len(atks)) if atks else 0,
                     "top": top_atk})

    ranked = sorted([r for r in rows if r["used"]], key=lambda r: (-r["pts"], -r["avg"]))
    missed = sorted([r for r in rows if r["missed"] > 0], key=lambda r: -r["missed"])
    bad = sorted([r for r in rows if r["bad"] > 0], key=lambda r: -r["bad"])
    used = sum(r["used"] for r in rows)
    num = lambda x: f"{x:.1f}".replace(".", ",")

    def line(r):
        t = r["top"]
        h = f" · héros {t['fh']}" if t["fh"] else ""
        return (f"**{r['n']}** (HDV {r['th']}) → **{t['foe']}** (HDV {t['fth']}{h}) : "
                f"{t['stars']} ⭐ {t['dest']} % · **{num(r['pts'])}** pts")

    tips = []
    for r in missed:
        if r["used"] == 0:
            tips.append(f"• **{r['n']}** : aucune attaque jouée, à sortir de la prochaine guerre")
        else:
            tips.append(f"• **{r['n']}** : {r['missed']} attaque(s) oubliée(s), à relancer")
    for r in bad:
        if r["bad"] >= 2 or (per == 1 and r["bad"] >= 1):
            tips.append(f"• **{r['n']}** : {r['bad']} attaque(s) ratée(s) sur plus faible ou égal, à accompagner")
    if not tips:
        tips.append("• Rien à signaler, tout le monde a joué. Bravo à l'équipe !")

    end = ts(war["endTime"])
    score_line = (f"**{us.get('name')}** {s1} ⭐ · {d1:.1f} %   —   {s2} ⭐ · {d2:.1f} % **{them.get('name')}**").replace(".", ",")
    desc = score_line + f"\n{war.get('teamSize')} contre {war.get('teamSize')} · {used}/{len(rows) * per} attaques jouées · fin <t:{int(end.timestamp())}:f>"
    how = "Points : étoiles nouvelles × difficulté (HDV et héros de l'adversaire comparés aux siens)"
    # #général : on célèbre la victoire (trophée, série de victoires), on encourage après une défaite
    streak = ((api_or_none(f"/clans/{q(our_tag)}") or {}).get("warWinStreak") or 0) if (s1, d1) > (s2, d2) and kind == "Guerre" else 0
    if (s1, d1) > (s2, d2):
        g_title = f"🏆 Victoire contre {them.get('name', '?')} !"
        cheer = f"🎉 **Bravo {clan_label}, belle guerre !**" + (f"\n🔥 **{streak}e victoire d'affilée**" if streak >= 2 else "")
    elif (s1, d1) < (s2, d2):
        g_title = f"❌ Défaite contre {them.get('name', '?')}"
        cheer = "💪 **On se reprend à la prochaine !**"
    else:
        g_title = f"🤝 Égalité contre {them.get('name', '?')}"
        cheer = "⚖️ **Égalité parfaite, il s'en est fallu de peu !**"
    general = {
        "username": "Gravaen",
        "embeds": [{
            "author": {"name": f"Bilan · {kind} · {clan_label}"},
            "title": g_title,
            "color": color,
            "description": cheer + "\n\n" + desc,
            "fields": [{"name": "🏅 Meilleurs attaquants", "value": cut([line(r) for r in ranked[:3]])}],
            "footer": {"text": how},
        }],
    }
    staff = {
        "username": "Gravaen · staff",
        "embeds": [{
            "author": {"name": f"Bilan staff · {kind} · {clan_label}"},
            "title": f"{title} contre {them.get('name', '?')}",
            "color": color,
            "description": desc,
            "fields": [
                {"name": "🏅 Classement des attaquants", "value": cut([line(r) for r in ranked[:5]])},
                {"name": "⏰ Attaques oubliées", "value": cut([f"{r['n']} — {r['missed']}" for r in missed]), "inline": True},
                {"name": "🥶 Attaques ratées (0–1 ⭐ sur plus faible ou égal)", "value": cut([f"{r['n']} — {r['bad']}" for r in bad]), "inline": True},
                {"name": "💡 Suggestion pour la prochaine guerre", "value": cut(tips)},
            ],
            "footer": {"text": how},
        }],
    }
    return general, staff


def from_site(w, our_tag):
    """Guerre au format de l'API reconstruite depuis data/clan.json (rattrapage) : positions, HDV, étoiles, destruction."""
    def side(ms, pfx):
        out = []
        for m in ms or []:
            atks = [{"defenderTag": ("t" if pfx == "m" else "m") + str(x[0]), "stars": x[1], "destructionPercentage": x[2],
                     "order": m["p"] * 10 + i} for i, x in enumerate(m.get("x") or [])]
            out.append({"tag": pfx + str(m["p"]), "name": m["n"], "townhallLevel": m["th"], "mapPosition": m["p"], "attacks": atks})
        return out
    return {"state": "warEnded", "teamSize": w.get("size"), "attacksPerMember": w.get("apm") or 2,
            "startTime": w.get("start", "").replace("-", "").replace(":", "").replace("Z", ".000Z"),
            "endTime": w["end"].replace("-", "").replace(":", "").replace("Z", ".000Z"),
            "clan": {"tag": our_tag, "name": "Gravaen", "stars": w.get("us", 0), "destructionPercentage": w.get("usPct", 0), "members": side(w.get("mine"), "m")},
            "opponent": {"tag": "#ADVERSAIRE", "name": w.get("opponent", "?"), "stars": w.get("them", 0), "destructionPercentage": w.get("themPct", 0), "members": side(w.get("theirs"), "t")}}


def wars_done(state):
    """Guerres terminées depuis moins de 48 h, pas encore annoncées."""
    seen = set(state.get("wars", []))
    found = []
    last = state.setdefault("lastwar", {})   # dernière photo de chaque guerre en cours (filet de sécurité)
    for label, tag in CLANS:
        cw = api_or_none(f"/clans/{q(tag)}/currentwar")
        if cw and cw.get("state") == "warEnded" and cw.get("endTime"):
            found.append((tag + cw["startTime"], cw, tag, label, "Guerre"))
            last.pop(tag, None)
        elif cw and cw.get("state") == "inWar" and cw.get("endTime"):
            last[tag] = cw
        else:
            # la guerre a disparu avant d'être vue terminée (nouvelle recherche lancée aussitôt) : bilan depuis la dernière photo
            old = last.get(tag)
            if old and old.get("endTime") and ts(old["endTime"]) <= NOW:
                found.append((tag + old["startTime"], old, tag, label, "Guerre"))
                last.pop(tag, None)
        lg = api_or_none(f"/clans/{q(tag)}/currentwar/leaguegroup")
        if lg and lg.get("state") in ("inWar", "ended"):
            for i, rnd in enumerate(lg.get("rounds") or []):
                for wt in rnd.get("warTags") or []:
                    if wt == "#0":
                        continue
                    w = api_or_none(f"/clanwarleagues/wars/{q(wt)}")
                    if not w or tag not in ((w.get("clan") or {}).get("tag"), (w.get("opponent") or {}).get("tag")):
                        continue
                    if w.get("state") == "warEnded" and w.get("endTime"):
                        found.append((wt, w, tag, label, f"Ligue de clans · manche {i + 1}"))
    out = []
    for wid, w, tag, label, kind in found:
        if wid in seen or NOW - ts(w["endTime"]) > datetime.timedelta(hours=48):
            continue
        out.append((wid, war_report(w, tag, label, kind)))
    return out


# ---------------------------------------------------------------------------
# 1 bis. Rappel de fin de guerre (#général) : à 6 h de la fin, qui n'a pas encore attaqué
# ---------------------------------------------------------------------------


def late_list(war, our_tag):
    side = war["clan"] if (war.get("clan") or {}).get("tag") == our_tag else war.get("opponent") or {}
    per = war.get("attacksPerMember") or 1
    out = []
    for m in sorted(side.get("members") or [], key=lambda m: m.get("mapPosition", 99)):
        done = len(m.get("attacks") or [])
        if done < per:
            out.append(m.get("name", "?") + (f" ({done}/{per})" if done else ""))
    return out


def end_reminders(state):
    """Guerres en cours (classique ou ligue) qui finissent dans moins de 6 h, rappel pas encore envoyé."""
    sent = set(state.get("reminders", []))
    found = []
    for label, tag in CLANS:
        cw = api_or_none(f"/clans/{q(tag)}/currentwar")
        if cw and cw.get("state") == "inWar":
            found.append((tag + cw["startTime"], cw, tag))
        lg = api_or_none(f"/clans/{q(tag)}/currentwar/leaguegroup")
        if lg and lg.get("state") == "inWar":
            for rnd in lg.get("rounds") or []:
                for wt in rnd.get("warTags") or []:
                    if wt == "#0":
                        continue
                    w = api_or_none(f"/clanwarleagues/wars/{q(wt)}")
                    if w and w.get("state") == "inWar" and tag in ((w.get("clan") or {}).get("tag"), (w.get("opponent") or {}).get("tag")):
                        found.append((wt, w, tag))
    out = []
    for wid, w, tag in found:
        left = ts(w["endTime"]) - NOW
        if wid in sent or not (datetime.timedelta(0) < left <= datetime.timedelta(hours=6)):
            continue
        late = late_list(w, tag)
        if not late:
            out.append((wid, None))   # tout le monde a attaqué : rien à poster
            continue
        h = max(1, round(left.total_seconds() / 3600))
        out.append((wid, {
            "username": "Gravaen",
            "embeds": [{
                "description": f"⏰ **{NOM.get(tag, tag)} · fin de guerre dans {h} h**\nPas encore attaqué : " + ", ".join(late),
                "color": 0xF8C801,
            }],
        }))
    return out


# ---------------------------------------------------------------------------
# 1 ter. Nouvel arrivant (#staff) : même analyse que la candidature express, avec l'action conseillée
# ---------------------------------------------------------------------------
HEROES = ("Barbarian King", "Archer Queen", "Minion Prince", "Grand Warden", "Royal Champion", "Dragon Duke")
HERO_FR = ("Roi", "Reine", "Prince", "Gardien", "Championne", "Duc")
CAPS = {7: (10, 0, 0, 0, 0, 0), 8: (20, 10, 0, 0, 0, 0), 9: (30, 30, 10, 0, 0, 0), 10: (40, 40, 20, 0, 0, 0),
        11: (50, 50, 30, 20, 0, 0), 12: (65, 65, 40, 40, 0, 0), 13: (75, 75, 50, 50, 25, 0), 14: (85, 85, 60, 60, 30, 0),
        15: (90, 90, 70, 65, 40, 10), 16: (95, 95, 80, 70, 45, 15), 17: (100, 100, 90, 75, 50, 20), 18: (110, 110, 95, 85, 55, 25)}
TIERS = ("Skeleton", "Barbarian", "Archer", "Wizard", "Valkyrie", "Witch", "Golem", "P.E.K.K.A", "Titan", "Dragon", "Electro", "Legend")
DIM = (("hdv", "Hôtel de ville", 15, "🏰"), ("her", "Héros", 25, "👑"), ("cla", "Classé", 15, "🏆"),
       ("gue", "Guerre", 20, "⚔️"), ("cap", "Capitale", 10, "🏛️"), ("don", "Dons", 15, "🤝"))


def analyse(p):
    """Même calcul que le Worker de la candidature express : score /100, rush, recommandation."""
    clamp = lambda x: max(0.0, min(1.0, x))
    th = p.get("townHallLevel") or 1
    caps = CAPS[min(18, max(7, th))]
    prev = CAPS.get(min(18, th - 1))
    lv = [next((h.get("level", 0) for h in p.get("heroes") or [] if h.get("name") == n and h.get("village") == "home"), 0) for n in HEROES]
    prog = sum(min(l, c) for l, c in zip(lv, caps)) / sum(caps) if sum(caps) else 0
    rush = 1 - sum(min(l, c) for l, c in zip(lv, prev)) / sum(prev) if prev and sum(prev) else 0
    tier = ((p.get("leagueTier") or {}).get("name")) or ((p.get("league") or {}).get("name")) or ""
    t0 = tier.replace(".", "")
    ti = next((i for i, t in enumerate(TIERS) if t0.startswith(t.replace(".", ""))), -1)
    cla = ti / (len(TIERS) - 1) if ti >= 0 else clamp((p.get("trophies") or 0) / 6000)
    ach = {a["name"]: a.get("value", 0) for a in p.get("achievements") or []}
    sc = {"hdv": clamp((th - 6) / 12), "her": prog, "cla": cla, "gue": clamp((p.get("warStars") or 0) / 2000),
          "cap": clamp((p.get("clanCapitalContributions") or 0) / 3000000), "don": clamp(ach.get("Friend in Need", 0) / 50000)}
    dims = [(k, lab, mx, ic, round(sc[k] * mx, 1)) for k, lab, mx, ic in DIM]
    raw = round(sum(d[4] for d in dims), 1)
    malus = round(min(rush, 0.5) * 60) if rush > 0.05 else 0
    total = max(0, round(raw - malus, 1))
    rushed, too = rush > 0.1, rush > 0.25
    if th < 7:
        reco = "HDV trop bas"
    elif too:
        reco = "Non recommandé : compte trop rushé"
    elif th >= 16 and total >= 60 and not rushed:
        reco = "Clan principal"
    else:
        reco = "Clan secondaire"
    return {"th": th, "total": total, "raw": raw, "malus": malus, "rush": round(rush * 100), "rushed": rushed, "too": too,
            "reco": reco, "tier": tier or "Non classé", "dims": dims, "lv": lv, "caps": caps}


def action(a, tag):
    """Action conseillée pour le staff selon le clan rejoint (même logique que la candidature express)."""
    r = a["reco"]
    if r == "HDV trop bas":
        return "🚫 **Exclure** : HDV trop bas", 0xC8412F
    if r.startswith("Non recommandé"):
        return "🚫 **Exclure** : compte trop rushé", 0xC8412F
    if tag == CLANS[0][1]:
        return ("✅ **Garder** : profil au niveau du principal", 0x2F8F55) if r == "Clan principal" else \
               ("↘️ **Déplacer vers Gravaen 2** : pas encore le niveau du principal", 0xE08A1E)
    return ("↗️ **Proposer pour Gravaen 1** : profil au niveau du principal", 0x2F8F55) if r == "Clan principal" else \
           (f"✅ **Garder** : bien placé dans {NOM.get(tag, 'son clan')}", 0x2F8F55)


def join_message(tag, clan_tag, p):
    a = analyse(p)
    act, color = action(a, clan_tag)
    bar = lambda v: ("🟩" if v >= 70 else "🟨" if v >= 40 else "🟥") * round(v / 10) + "⬛" * (10 - round(v / 10))
    heroes = " · ".join(f"{HERO_FR[i]} **{a['lv'][i]}**/{a['caps'][i]}" for i in range(6) if a["caps"][i] > 0) or "—"
    rush = (f"🔴 Trop rushé : héros à **{a['rush']} %** sous le max de l'HDV {a['th'] - 1}" if a["too"]
            else f"🟠 Rushé : héros à **{a['rush']} %** sous le max de l'HDV {a['th'] - 1}" if a["rushed"]
            else f"🟢 Non rushé ({a['rush']} %)")
    link = "https://link.clashofclans.com/fr?action=OpenPlayerProfile&tag=" + urllib.parse.quote(tag.replace("#", ""))
    ico = (p.get("leagueTier") or {}).get("iconUrls") or {}
    icon = ico.get("small") or ico.get("large")
    return {
        "username": "Gravaen · arrivées",
        "embeds": [{
            "author": {"name": f"Nouvel arrivant · {NOM.get(clan_tag, clan_tag)}",
                       **({"icon_url": icon} if icon else {})},
            "thumbnail": {"url": "https://raw.githubusercontent.com/ClashKingInc/ClashKingAssets/main/assets/buildings/home-village/town_hall/level_"
                                 + str(min(18, max(1, a["th"]))) + ".webp"},
            "title": f"{p.get('name', '?')} a rejoint {NOM.get(clan_tag, clan_tag)}",
            "url": link,
            "color": color,
            "description": f"## {a['total']} / 100\n{act}" + (f"\n-# Score brut {a['raw']} · malus rush -{a['malus']}" if a["malus"] else ""),
            "fields": [
                {"name": "🏷️ Tag", "value": f"`{tag}`", "inline": True},
                {"name": "🏰 HDV", "value": f"**{a['th']}**", "inline": True},
                {"name": "⭐ Niveau", "value": f"**{p.get('expLevel', '?')}**", "inline": True},
                {"name": "🏆 Ligue", "value": f"{a['tier']}\n{p.get('trophies', 0)} trophées", "inline": True},
                {"name": "⚔️ Étoiles de guerre", "value": f"**{p.get('warStars', 0)}**", "inline": True},
                {"name": "🛡️ Rôle", "value": ROLE.get(p.get("role"), "Membre"), "inline": True},
                {"name": "👑 Héros", "value": heroes},
                {"name": "📉 Rush", "value": rush},
                {"name": "📊 Scores sur 100", "value": "\n".join(
                    f"{ic} {bar(round(v / mx * 100))} **{round(v / mx * 100)}** {lab}" for k, lab, mx, ic, v in a["dims"])},
            ],
            "footer": {"text": "Arrivée détectée en jeu · premier passage dans nos clans"},
            "timestamp": NOW.isoformat(timespec="seconds"),
        }],
    }


# ---------------------------------------------------------------------------
# 2. Activité, façon ClashPerk : à chaque passage (toutes les 15 min), on relit les compteurs
#    de chaque membre ; dès qu'un compteur bouge, le joueur était en ligne.
#    On en tire « vu il y a… » et un score d'activité sur les 7 derniers jours.
# ---------------------------------------------------------------------------
# succès du jeu qui bougent quand le joueur joue (pillage, dons, obstacles, capitale, jeux de clan…)
ACHV = ("Gold Grab", "Elixir Escapade", "Heroic Heist", "Friend in Need", "Sharing is caring", "Siege Sharer",
        "Nice and Tidy", "Conqueror", "War Hero", "War League Legend", "Games Champion", "Aggressive Capitalism",
        "Most Valuable Clanmate", "Well Seasoned", "Un-Build It", "Superb Work", "Counterspell", "Monolith Masher",
        "Get those Goblins!", "Bust This!", "Humiliator")


def fingerprint(p):
    a = {x["name"]: x.get("value", 0) for x in p.get("achievements") or []}
    keys = [p.get(k, 0) for k in ("donations", "donationsReceived", "attackWins", "warStars", "clanCapitalContributions",
                                  "expLevel", "builderBaseTrophies", "townHallLevel")]
    keys += [a.get(n, 0) for n in ACHV]
    keys += [sum(h.get("level", 0) for h in p.get("heroes") or []), sum(t.get("level", 0) for t in p.get("troops") or []),
             sum(t.get("level", 0) for t in p.get("spells") or []), p.get("name")]
    return "|".join(map(str, keys))


def track(state):
    """Met à jour, pour chaque membre, son empreinte, sa dernière activité et ses heures d'activité."""
    seen = state.setdefault("seen", {})
    before = set(seen)          # membres connus au passage précédent
    newbies = []                # (tag, clan, profil) des membres absents au passage précédent
    hour = NOW.strftime("%Y-%m-%dT%H")
    limit = (NOW - datetime.timedelta(days=8)).strftime("%Y-%m-%dT%H")
    members = {}
    tracked = set(state.get("clans") or [CLANS[0][1], CLANS[1][1]])   # clans déjà suivis au passage précédent
    for label, tag in CLANS:
        c = api_or_none(f"/clans/{q(tag)}") or {}
        fresh = tag not in tracked   # clan tout juste ajouté : ses membres actuels ne sont pas des arrivées
        for m in c.get("memberList") or []:
            p = api_or_none(f"/players/{q(m['tag'])}")
            if not p:
                continue
            fp = fingerprint(p)
            try:
                DIAG.setdefault(tag, []).append(analyse(p)["total"])
            except Exception:
                pass
            if m["tag"] not in before and not fresh:
                newbies.append((m["tag"], tag, p))
            s = seen.setdefault(m["tag"], {"since": NOW.isoformat(timespec="seconds"), "h": []})
            season = NOW.strftime("%Y-%m-01") if NOW.day > 1 or NOW.hour >= 5 else (NOW - datetime.timedelta(days=1)).strftime("%Y-%m-01")
            if s.get("ms") != season:  # nouvelle saison : on repart de zéro
                s["ms"], s["md"], s["ma"] = season, [], 0
            if "ma" not in s:      # score d'activité façon ClashPerk : on part des heures déjà relevées cette saison
                s["ma"] = len([h for h in s["h"] if h >= season])
            if "fp" in s and s["fp"] != fp:
                s["last"] = NOW.isoformat(timespec="seconds")
                if hour not in s["h"]:
                    s["h"].append(hour)
                    s["ma"] = s.get("ma", 0) + 1   # +1 par heure où une activité est repérée (dons, attaques, trophées, améliorations…)
                if NOW.strftime("%Y-%m-%d") not in s["md"]:
                    s["md"].append(NOW.strftime("%Y-%m-%d"))
            s["fp"] = fp
            s["h"] = [h for h in s["h"] if h >= limit]
            s.update(n=m.get("name"), r=m.get("role"), c=label, th=m.get("townHallLevel"), don=p.get("donations", 0))
            members[m["tag"]] = s
    state["seen"] = members  # les partis sortent du suivi
    state["clans"] = [t for _, t in CLANS]
    state.setdefault("tracking", NOW.isoformat(timespec="seconds"))

    # Arrivées : seul un joueur jamais vu dans Gravaen 1 ni Gravaen 2 est signalé.
    # Un joueur déjà passé chez nous (parti puis revenu, ou changé de clan) a un profil connu : aucun message.
    # Au tout premier passage, on mémorise simplement tout le monde.
    ready = "known" in state
    known = set(state.get("known") or []) | before | set(members)
    joins = [(t, c, p) for t, c, p in newbies if ready and t not in set(state.get("known") or [])]
    state["known"] = sorted(known)[-3000:]
    log = [j for j in state.get("joins") or [] if NOW - datetime.datetime.fromisoformat(j["d"]) < datetime.timedelta(days=90)]
    log += [{"t": t, "d": NOW.isoformat(timespec="seconds")} for t, c, p in joins]
    state["joins"] = log
    return joins


def ago(iso):
    if not iso:
        return "pas vu depuis le début du suivi"
    d = NOW - datetime.datetime.fromisoformat(iso)
    if d < datetime.timedelta(hours=1):
        return "vu il y a moins d'1 h"
    if d < datetime.timedelta(days=1):
        return f"vu il y a {int(d.total_seconds() // 3600)} h"
    return f"vu il y a {d.days} j"


def activity(s, days):
    """Score sur 100 : jours où il a joué (70 pts) + nombre d'heures actives (30 pts), sur la période."""
    start = (NOW - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H")
    hrs = [h for h in s["h"] if h >= start]
    d = len({h[:10] for h in hrs})
    return round(70 * min(1, d / days) + 30 * min(1, len(hrs) / (3 * days))), d, len(hrs)


def best_of_season():
    """Meilleur joueur de la saison en cours, par clan (data/players.json, même classement que le site)."""
    try:
        with open("data/players.json", encoding="utf-8") as f:
            pl = (json.load(f).get("players") or {})
    except Exception:
        return {}
    best = {}
    for tag, x in pl.items():
        c = x.get("c")
        if c and (c not in best or (x.get("score") or 0) > (best[c][1] or 0)):
            best[c] = (tag, x.get("score") or 0)
    LBL = {"main": "Clan principal", "second": "Clan secondaire", "third": "Troisième clan"}
    return {LBL[c]: t for c, (t, _) in best.items() if c in LBL}


def activity_report(state, test=False):
    """Rapport du lundi, un message par clan (Clan 1 = principal, Clan 2 = secondaire), ultra court :
    qui exclure, rétrograder, promouvoir, selon nos règles.
    Exclusion = Membre inactif 4 jours, Aîné inactif 7 jours (le non-respect de la stratégie reste à l'appréciation du chef).
    Aîné = très actif et 3 guerres de clans · Adjoint = 3 mois dans le clan et meilleur joueur de la saison."""
    since = datetime.datetime.fromisoformat(state["tracking"])
    days = max(1, min(7, round((NOW - since).total_seconds() / 86400)))
    best = best_of_season()
    num = {"Clan principal": "Clan 1", "Clan secondaire": "Clan 2", "Troisième clan": "Clan 3"}
    out = []
    for label, tag_clan in CLANS:
        rs = []
        for tag, s in state["seen"].items():
            if s.get("c") == label:
                sc, d, _h = activity(s, days)
                rs.append((tag, s, sc, d))
        if not rs:
            continue
        excl, demote, promo, adj = [], [], [], []
        for tag, s, sc, d in rs:
            n, r = s.get("n", "?"), s.get("r")
            who = f"**{n}**"
            ref = s.get("last") or s.get("since") or state["tracking"]
            idle = (NOW - datetime.datetime.fromisoformat(ref)).days
            idle_txt = f"inactif depuis {idle} j" if s.get("last") else f"aucune activité depuis {idle} j (début du suivi)"
            months = (NOW - datetime.datetime.fromisoformat(s.get("since", state["tracking"]))).days / 30.4
            if r == "member" and idle >= 4:
                excl.append(f"{who} Membre · {idle_txt}")
            elif r == "admin" and idle >= 7:
                excl.append(f"{who} Aîné · {idle_txt}")
            elif r == "coLeader" and idle >= 7:
                demote.append(f"{who} Adjoint → Aîné · {idle_txt}")
            elif r == "admin" and sc < 40:
                demote.append(f"{who} Aîné → Membre · actif {d}/{days} j seulement")
            elif r == "member" and sc >= 70:
                promo.append(f"{who} Membre → Aîné · actif {d}/{days} j · *vérifier 3 GDC*")
            if r == "admin" and best.get(label) == tag:
                anc = "3 mois ✓" if months >= 3 else ("ancienneté à vérifier" if (NOW - since).days < 92 else f"{months:.0f} mois ✗")
                adj.append(f"{who} Aîné → Adjoint · meilleur joueur de la saison · {anc}")
        total = len(excl) + len(demote) + len(promo) + len(adj)
        f = lambda xs: "\n".join("• " + x for x in xs[:15]) + (f"\n… et {len(xs) - 15} autre(s)" if len(xs) > 15 else "")
        fields = []
        if excl:
            fields.append({"name": f"🔴 Exclure · {len(excl)}", "value": f(excl)})
        if demote:
            fields.append({"name": f"🟠 Rétrograder · {len(demote)}", "value": f(demote)})
        if promo:
            fields.append({"name": f"🟢 Promouvoir Aîné · {len(promo)}", "value": f(promo)})
        if adj:
            fields.append({"name": f"⭐ Promouvoir Adjoint · {len(adj)}", "value": f(adj)})
        avg = round(sum(r[2] for r in rs) / len(rs))
        note = (f"🧪 Test · suivi depuis le <t:{int(since.timestamp())}:d>\n" if test else "")
        out.append({
            "username": "Gravaen · staff",
            "embeds": [{
                "author": {"name": ("🧪 TEST · " if test else "") + f"{num[label]} · {tag_clan} · recommandations de la semaine"},
                "title": (f"{total} décision(s) à prendre" if total else "✅ Rien à faire cette semaine"),
                "color": 0xC8412F if excl else (0xE08A1E if demote else 0x2F8F55),
                "description": note + f"{len(rs)} membres · activité moyenne {avg}/100 (sur {days} j)",
                "fields": fields,
                "footer": {"text": "Exclusion : 4 j d'inactivité (Membre), 7 j (Aîné) · Aîné = actif + 3 GDC · Adjoint = 3 mois + meilleur joueur"},
            }],
        })
    return out


# ---------------------------------------------------------------------------
# 3. Meilleurs joueurs de la saison : publié une fois, au changement de saison
#    (classement de data/players.json, le même que le simulateur et la page classement)
# ---------------------------------------------------------------------------
CATS = {"cwl": "Ligue de clans", "gdc": "Guerre", "cap": "Capitale", "rk": "Classé", "act": "Activité", "don": "Dons"}
BADGE = (("gdc", "⚔️ Chef de guerre"), ("cwl", "🛡️ Maître de la Ligue"), ("cap", "🏰 Bâtisseur de Capitale"),
         ("rk", "🏆 Compétiteur"), ("act", "🔥 Infatigable"), ("don", "🤝 Cœur du clan"))
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def season_end(start):
    """La saison suivante commence le 1er du mois suivant, à 5 h UTC."""
    return datetime.datetime(start.year + (start.month == 12), start.month % 12 + 1, 1, 5, tzinfo=datetime.timezone.utc)


def pts(x):
    return (f"{x:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def rang(r):
    return "1er" if r == 1 else f"{r}e"


def phrase(i, x, poly):
    rk = sorted([(r, k) for k, r in (x.get("r") or {}).items() if r], key=lambda t: t[0])
    PREP = {"cwl": "en Ligue de clans", "gdc": "en Guerre", "cap": "en Capitale", "rk": "aux trophées", "act": "en Activité", "don": "aux dons"}
    groups = {}
    for r, k in rk[:3]:
        groups.setdefault(r, []).append(PREP[k])
    bits = []
    for r, ks in groups.items():
        bits.append(rang(r) + " " + (", ".join(ks[:-1]) + " et " + ks[-1] if len(ks) > 1 else ks[0]))
    if poly:
        bits.append("classé dans les 6 catégories")
    if (x.get("hp") or 0) >= 0.97:
        bits.append(f"HDV {x.get('th')} aux héros au max")
    if not bits:
        return ""
    txt = ", ".join(bits)
    lead = "Saison monstrueuse : " if i == 0 else "Très grosse saison : " if i < 3 else "Saison solide : " if i < 6 else ""
    txt = lead + txt
    end = ". Il porte Gravaen au sommet." if i == 0 else "."
    return "> " + txt[0].upper() + txt[1:] + end


def season_report(pj, test=False):
    players = sorted((pj.get("players") or {}).values(), key=lambda x: -(x.get("score") or 0))
    players = [x for x in players if (x.get("score") or 0) > 0]
    start = datetime.datetime.strptime(pj["season"], "%Y-%m-%d").replace(hour=5, tzinfo=datetime.timezone.utc)
    end = season_end(start)
    name = MOIS[(end - datetime.timedelta(days=3)).month - 1].capitalize() + f" {(end - datetime.timedelta(days=3)).year}"
    heist = sorted([x for x in players if (x.get("dee") or 0) > 0], key=lambda x: -x["dee"])[:3]
    heist_names = {x["n"] for x in heist}
    lines = []
    medal = ["### 🥇 ", "### 🥈 ", "### 🥉 "]
    for i, x in enumerate(players[:10]):
        poly = sum(1 for v in (x.get("p") or {}).values() if v > 0) >= 6
        badges = (["👑 Champion de la saison"] if i == 0 else []) + [b for k, b in BADGE if (x.get("r") or {}).get(k) == 1]
        if poly:
            badges.append("🌟 Polyvalent")
        if (x.get("hp") or 0) >= 0.97:
            badges.append("💎 Compte accompli")
        if x["n"] in heist_names:
            badges.append("💰 Braqueur")
        head = (medal[i] if i < 3 else f"### {i + 1}. ") + f"{x['n']} — {pts(x['score'])} pts"
        lines.append("\n".join([head] + badges + ([phrase(i, x, poly)] if phrase(i, x, poly) else [])))
    top10 = {x["n"] for x in players[:10]}
    out = [x["n"] for x in heist if x["n"] not in top10]
    body = "\n\n".join(lines)
    if out:
        body += "\n\n-# 💰 Braqueur hors top 10 : " + ", ".join(out)
    ab = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
    sub = f"-# Saison du {start.day} {ab[start.month - 1]} au {end.day} {ab[end.month - 1]} · {len(players)} joueurs classés · deux clans réunis"
    return {
        "username": "Gravaen · staff",
        "embeds": [{
            "title": ("🧪 TEST · " if test else "") + f"🏆 Meilleurs joueurs – {name}",
            "color": 0xF8C801,
            "description": (sub + ("\n-# ⚠️ Saison en cours : classement provisoire" if test else "") + "\n\n" + (body or "Aucun joueur classé cette saison."))[:4096],
            "footer": {"text": "Classement de la saison · Gravaen"},
        }],
    }


def main():
    state = load_state()
    state.setdefault("wars", [])
    state.pop("snaps", None)  # ancienne méthode (photo quotidienne), remplacée par le suivi continu

    # rattrapage d'un bilan raté : BILAN_RATTRAPAGE = adresse d'une publication du site (sa copie de data/clan.json)
    src = os.environ.get("BILAN_RATTRAPAGE", "").strip().rstrip("/")
    if src and GEN:
        try:
            req = urllib.request.Request(src + "/data/clan.json", headers={"User-Agent": UA})
            site = json.load(urllib.request.urlopen(req, timeout=20))
            for key, (label, tag) in zip(("main", "second", "third"), CLANS):
                w = ((site.get("clans") or {}).get(key) or {}).get("war") or {}
                if w.get("state") == "inWar" and w.get("mine") and w.get("end") and w.get("start"):
                    war = from_site(w, tag)
                    wid = tag + war["startTime"]
                    if wid in state["wars"]:
                        continue
                    g, st = war_report(war, tag, label, "Guerre")
                    post(g, GEN)
                    if HOOK and HOOK != GEN:
                        post(st, HOOK)
                    state["wars"].append(wid)
                    print("bilan rattrapé :", wid)
        except Exception as e:
            print(f"  rattrapage impossible : {e}", file=sys.stderr)

    if not GEN:
        print("Aucun webhook Discord : rien n'est posté.")
    else:
        for wid, (msg_gen, msg_staff) in wars_done(state):
            try:
                post(msg_gen, GEN)
                if HOOK and HOOK != GEN:
                    post(msg_staff, HOOK)
                state["wars"].append(wid)
                print("bilan posté :", wid)
            except Exception as e:
                print(f"  bilan {wid} non posté : {e}", file=sys.stderr)
    state["wars"] = state["wars"][-60:]

    rem = state.setdefault("reminders", [])
    if GEN:
        for wid, msg in end_reminders(state):
            try:
                if msg:
                    post(msg, GEN)
                    print("rappel de fin de guerre posté :", wid)
                rem.append(wid)
            except Exception as e:
                print(f"  rappel {wid} non posté : {e}", file=sys.stderr)
    state["reminders"] = rem[-60:]

    # nettoyage unique : à l'ajout de Gravaen 3 (1er décembre, vers 22 h UTC), ses membres ont été comptés comme arrivées
    if not state.get("fix_g3"):
        g3 = {m["tag"] for m in (api_or_none(f"/clans/{q(CLANS[2][1])}") or {}).get("memberList") or []}
        if g3:
            state["joins"] = [j for j in state.get("joins") or [] if not (j.get("t") in g3 and str(j.get("d", "")).startswith("2026-12-01T22:0"))]
            state["fix_g3"] = 1
    joins = track(state)
    # pour le site : scores des membres (comparaison « top X % ») et arrivées des 30 derniers jours
    try:
        recent = sum(1 for j in state.get("joins") or [] if NOW - datetime.datetime.fromisoformat(j["d"]) < datetime.timedelta(days=30))
        os.makedirs("data", exist_ok=True)
        with open("data/diag.json", "w", encoding="utf-8") as f:
            json.dump({"updated": NOW.isoformat(timespec="seconds"), "joined30": recent,
                       "main": sorted(DIAG.get(CLANS[0][1], []), reverse=True),
                       "second": sorted(DIAG.get(CLANS[1][1], []), reverse=True),
                       "third": sorted(DIAG.get(CLANS[2][1], []), reverse=True)}, f)
    except Exception as e:
        print(f"  diag.json non écrit : {e}", file=sys.stderr)
    if HOOK:
        for t, c, p in joins:
            try:
                post(join_message(t, c, p))
                print("arrivée signalée :", t)
            except Exception as e:
                print(f"  arrivée {t} non signalée : {e}", file=sys.stderr)

    # fiche d'arrivée envoyée à la main (onglet Actions, champ « fiche_joueur »)
    one = os.environ.get("FICHE_JOUEUR", "").strip().upper()
    if HOOK and one:
        one = "#" + one.lstrip("#")
        p = api_or_none(f"/players/{q(one)}")
        ctag = ((p or {}).get("clan") or {}).get("tag")
        if p and ctag in NOM:
            try:
                post(join_message(one, ctag, p))
                print("fiche envoyée :", one)
            except Exception as e:
                print(f"  fiche {one} non envoyée : {e}", file=sys.stderr)
        else:
            print(f"  fiche {one} : joueur introuvable ou hors de nos clans", file=sys.stderr)

    # rapport du lundi soir (à partir de 18 h, heure de Paris), une fois par semaine, après 6 jours de suivi
    weekly = state.get("weekly")
    due = NOW.weekday() == 0 and NOW.hour >= 17 and (not weekly or NOW - datetime.datetime.fromisoformat(weekly) > datetime.timedelta(days=6))
    if HOOK and due:
        if NOW - datetime.datetime.fromisoformat(state["tracking"]) >= datetime.timedelta(days=6):
            try:
                for _m in activity_report(state):
                    post(_m)
                state["weekly"] = NOW.isoformat(timespec="seconds")
                print("rapport d'activité posté")
            except Exception as e:
                print(f"  rapport d'activité non posté : {e}", file=sys.stderr)
        else:
            print("rapport d'activité : suivi trop récent")

    # rapport de test, lancé à la main depuis l'onglet Actions
    if HOOK and os.environ.get("STAFF_TEST") == "true":
        try:
            for _m in activity_report(state, test=True):
                post(_m)
            print("rapport de test posté")
        except Exception as e:
            print(f"  rapport de test non posté : {e}", file=sys.stderr)

    # meilleurs joueurs : la saison vient de changer (clan.py a déjà écrit la nouvelle) → on publie l'ancienne
    try:
        with fetch_pages("players.json") as r:
            old_pj = json.loads(r.read().decode())
    except Exception:
        old_pj = {}
    try:
        with open("data/players.json", encoding="utf-8") as f:
            new_pj = json.load(f)
    except Exception:
        new_pj = {}
    done = state.setdefault("seasons", [])
    if GEN and old_pj.get("season") and new_pj.get("season") and old_pj["season"] != new_pj["season"] and old_pj["season"] not in done:
        try:
            post(season_report(old_pj), GEN)
            done.append(old_pj["season"])
            print("meilleurs joueurs de la saison postés :", old_pj["season"])
        except Exception as e:
            print(f"  meilleurs joueurs non postés : {e}", file=sys.stderr)
    if os.environ.get("STAFF_TEST_SAISON") == "true":  # diagnostic dans le journal
        from collections import Counter
        P = new_pj.get("players") or {}
        print("joueurs par clan :", dict(Counter(x.get("c") for x in P.values())))
        for x in sorted(P.values(), key=lambda x: -(x.get("score") or 0))[:15]:
            print("  ", x.get("c"), x.get("n"), x.get("score"), x.get("v"))
        for x in [x for x in P.values() if x.get("c") == "main"][:8]:
            print("  main", x.get("n"), x.get("score"), x.get("v"), x.get("p"))
    if GEN and os.environ.get("STAFF_TEST_SAISON") == "true" and new_pj.get("players"):
        try:
            post(season_report(new_pj, test=True), GEN)
            print("classement de test posté")
        except Exception as e:
            print(f"  classement de test non posté : {e}", file=sys.stderr)

    os.makedirs("data", exist_ok=True)
    with open("data/staff.json", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
