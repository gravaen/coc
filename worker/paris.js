// Paris de la Ligue de clans (jetons fictifs, sans argent réel) pour les 3 clans Gravaen.
// - toutes les 10 min (cron) : ouvre les paris d'une manche dès la préparation, les ferme au début de la bataille,
//   paie à la fin de la guerre et publie le classement final de la ligue ;
// - /interactions : boutons et menus Discord (parier, mon solde, classement).
// Variables : DB (base D1 « gravaen-paris »), DISCORD_BOT_TOKEN, DISCORD_PUBLIC_KEY, PARIS_CHANNEL_ID, COC_TOKEN.

import { AVATAR } from "./grigou.js";
const COC = "https://cocproxy.royaleapi.dev/v1";
const DAPI = "https://discord.com/api/v10";
export const CLANS = [["#2C0CVRCPV", "Gravaen 1"], ["#2J0UPJVQJ", "Gravaen 2"], ["#2C09JVY2J", "Gravaen 3"]];
const ACTIFS = ["#2C0CVRCPV"];   // paris sur Gravaen 1 seulement pour commencer (ajouter un tag ici pour un autre clan)
const DEPART = 1000;       // jetons de départ à chaque ligue
const MISE_MIN = 10;
const MARGE_RES = 0.06;    // marge de la banque sur les cotes « résultat »
const MARGE_MVP = 0.10;    // et sur « meilleur attaquant »
const MIN_PARIS_CLASSEMENT = 5; // pour gagner la ligue, il faut avoir parié au moins 5 fois
const PIED = "Jetons fictifs, sans argent réel";
const JAUNE = 0xf8c801;

// ---------- cotes ----------
// étoiles attendues d'une attaque selon l'écart d'HDV (attaquant − défenseur) et la progression de ses héros (0 à 1)
export function etoiles(ecart, hp) {
  const base = ecart >= 2 ? 2.9 : ecart === 1 ? 2.7 : ecart === 0 ? 2.2 : ecart === -1 ? 1.5 : ecart === -2 ? 0.9 : 0.5;
  return Math.max(0, Math.min(3, base + ((hp == null ? 0.85 : hp) - 0.85) * 2));   // héros au max : +0,3 étoile ; très en retard : jusqu'à −1
}
// progression des héros d'un joueur par rapport au maximum de son HDV (même table que la fiche diagnostic)
const HCAPS = { 7: [10, 0, 0, 0, 0, 0], 8: [20, 10, 0, 0, 0, 0], 9: [30, 30, 10, 0, 0, 0], 10: [40, 40, 20, 0, 0, 0], 11: [50, 50, 30, 20, 0, 0], 12: [65, 65, 40, 40, 0, 0], 13: [75, 75, 50, 50, 25, 0], 14: [85, 85, 60, 60, 30, 0], 15: [90, 90, 70, 65, 40, 10], 16: [95, 95, 80, 70, 45, 15], 17: [100, 100, 90, 75, 50, 20], 18: [110, 110, 95, 85, 55, 25] };
const HNOMS = ["Barbarian King", "Archer Queen", "Minion Prince", "Grand Warden", "Royal Champion", "Dragon Duke"];
export function progHeros(p) {
  const caps = HCAPS[Math.min(18, Math.max(7, p.townHallLevel || 7))], tot = caps.reduce((a, b) => a + b, 0);
  const lv = HNOMS.map((n) => ((p.heroes || []).find((h) => h.name === n && h.village === "home") || {}).level || 0);
  return tot ? lv.reduce((a, l, i) => a + Math.min(l, caps[i]), 0) / tot : 1;
}
async function herosDe(env, membres) {   // vrais héros de chaque joueur (API du jeu), en parallèle
  const r = await Promise.all(membres.map((x) => coc(env, "/players/" + encodeURIComponent(x.tag)).catch(() => null)));
  const o = {};
  r.forEach((p, i) => { if (p) o[membres[i].tag] = progHeros(p); });
  return o;
}
function phi(x) { // loi normale cumulée
  const t = 1 / (1 + 0.3275911 * Math.abs(x) / Math.SQRT2);
  const y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x / 2);
  return x >= 0 ? (1 + y) / 2 : (1 - y) / 2;
}
const cote = (p, marge, max) => Math.max(1.05, Math.min(max, Math.round(100 / (p * (1 + marge))) / 100));
// « jeudi 3 décembre à 23:41 » en heure de Paris, écrit par le bot (les dates de Discord suivent la langue de chaque appli)
export function dateFr(t) {
  const d = new Date(t * 1000);
  try {
    const p = Object.fromEntries(new Intl.DateTimeFormat("fr-FR", { timeZone: "Europe/Paris", weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(d).map((x) => [x.type, x.value]));
    return p.weekday + " " + p.day + " " + p.month + " à " + p.hour + ":" + p.minute;
  } catch (e) {
    const J = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"], M = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
    const y = d.getUTCFullYear(), dst = (m, w) => { const x = new Date(Date.UTC(y, m + 1, 0)); x.setUTCDate(x.getUTCDate() - x.getUTCDay()); return x; };
    const ete = d >= dst(2) && d < dst(9), q = new Date(d.getTime() + (ete ? 2 : 1) * 3600000);
    return J[q.getUTCDay()] + " " + q.getUTCDate() + " " + M[q.getUTCMonth()] + " à " + String(q.getUTCHours()).padStart(2, "0") + ":" + String(q.getUTCMinutes()).padStart(2, "0");
  }
}
export const fmt = (c) => c.toFixed(2).replace(".", ",");

// nous et eux : listes triées par position sur la carte, [{tag, name, th, hp}]
export function cotes(nous, eux, fN = 1, fE = 1) {
  const n = Math.min(nous.length, eux.length);
  let eN = 0, eE = 0;
  const att = [];
  for (let i = 0; i < n; i++) {
    const a = nous[i], d = eux[i];
    let x = etoiles(a.th - d.th, a.hp);
    // niveau réel : sa moyenne d'étoiles en guerre et ligue (90 jours), d'autant plus prise en compte qu'il a beaucoup attaqué
    const pf = a.perf;
    if (pf && pf.n) x = (pf.n * pf.moy + 6 * x) / (pf.n + 6);
    let y = etoiles(d.th - a.th, d.hp);
    const pe = d.perf;   // adversaire : ses vraies étoiles par attaque dans son journal de guerre
    if (pe && pe.n) { const k = Math.min(pe.n, 6); y = (k * pe.moy + 6 * y) / (k + 6); }   // au plus moitié journal, moitié HDV
    eN += x; eE += y;
    att.push({ tag: a.tag, name: a.name, th: a.th, s: x + 0.6 * ((a.hp == null ? 0.85 : a.hp) - 0.85) + (pf && pf.n ? 0.8 * (pf.tri - 0.5) * pf.n / (pf.n + 6) : 0) });
  }
  eN *= fN; eE *= fE;   // forme dans la ligue : un clan qui fait mieux (ou moins bien) que prévu aux manches précédentes
  // incertitude : le hasard des attaques, plus ~18 % d’erreur du calcul lui-même (niveau réel des joueurs, stratégie)
  const sigma = Math.sqrt(2 * n * 0.8 + 2 * Math.pow(0.18 * (eN + eE) / 2, 2)) || 1;
  const pV = Math.min(0.97, Math.max(0.03, phi((eN - eE) / sigma)));
  // meilleur attaquant : plus il fait d'étoiles attendues, plus il a de chances (les égalités à 3 étoiles se jouent au %)
  const w = att.map((x) => Math.exp(x.s / 0.45)), W = w.reduce((s, x) => s + x, 0);
  const mvp = att.map((x, i) => ({ tag: x.tag, name: x.name, th: x.th, p: w[i] / W, c: cote(w[i] / W, MARGE_MVP, 30) }))
    .sort((a, b) => b.p - a.p).slice(0, 25);
  return { attendu: [Math.round(eN), Math.round(eE)], pV, v: cote(pV, MARGE_RES, 15), d: cote(1 - pV, MARGE_RES, 15), mvp };
}

// ---------- outils ----------
async function coc(env, path) {
  const r = await fetch(COC + path, { headers: { Authorization: "Bearer " + env.COC_TOKEN } });
  if (!r.ok) return null;
  return r.json();
}
async function discord(env, method, path, body) {
  const r = await fetch(DAPI + path, { method, headers: { Authorization: "Bot " + env.DISCORD_BOT_TOKEN, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  return r.ok ? (r.status === 204 ? {} : r.json()) : null;
}
const unix = (t) => { const m = String(t || "").match(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)/); return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) / 1000 : 0; };
const ordre = (side) => (side.members || []).slice().sort((a, b) => a.mapPosition - b.mapPosition);


// ---------- Grigou : les paris sont postés par un webhook du bot (nom et image à part), les boutons restent reliés à l'appli ----------
const NOM_PARIS = "Bookmaker Gobelin";
const ORGA = "1390765288605089914";   // Clasheur : s'il est le seul parieur deux manches de suite, pas de bilan public
async function hook(env) {
  const r = await env.DB.prepare("SELECT v FROM reglages WHERE k='webhook'").first();
  if (r) return JSON.parse(r.v);
  const h = await discord(env, "POST", "/channels/" + env.PARIS_CHANNEL_ID + "/webhooks", { name: NOM_PARIS, avatar: AVATAR });
  if (!h || !h.token) return null;   // permission « Gérer les webhooks » absente : on poste avec le bot
  const v = { id: h.id, token: h.token };
  await env.DB.prepare("INSERT OR REPLACE INTO reglages (k, v) VALUES ('webhook', ?)").bind(JSON.stringify(v)).run();
  return v;
}
async function poster(env, body, salon) {   // renvoie { id, wh } ou null
  if (!salon) {
    const h = await hook(env);
    if (h) {
      const r = await fetch(DAPI + "/webhooks/" + h.id + "/" + h.token + "?wait=true&with_components=true", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (r.ok) return { id: (await r.json()).id, wh: 1 };
      if (r.status === 404) await env.DB.prepare("DELETE FROM reglages WHERE k='webhook'").run();   // webhook supprimé : recréé au prochain passage
    }
  }
  const m = await discord(env, "POST", "/channels/" + (salon || env.PARIS_CHANNEL_ID) + "/messages", body);
  return m ? { id: m.id, wh: 0 } : null;
}
async function modifier(env, messageId, o, body, salon) {
  if (o && o.wh && !salon) {
    const h = await hook(env);
    if (h) { const r = await fetch(DAPI + "/webhooks/" + h.id + "/" + h.token + "/messages/" + messageId + "?with_components=true", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); return r.ok ? {} : null; }
  }
  return discord(env, "PATCH", "/channels/" + (salon || env.PARIS_CHANNEL_ID) + "/messages/" + messageId, body);
}


// ---------- forme dans la ligue : guerres terminées du groupe (8 clans), gardées en base une fois finies ----------
function attenduSide(a, b) {   // étoiles attendues du camp a contre b, en miroir, d'après les HDV
  const A = ordre(a), B = ordre(b), n = Math.min(A.length, B.length);
  let e = 0; for (let i = 0; i < n; i++) e += etoiles(A[i].townhallLevel - B[i].townhallLevel, null);
  return e;
}
async function groupe(env, g, budget) {
  const S = {};
  for (const r of (await env.DB.prepare("SELECT k, v FROM reglages WHERE k LIKE 'g:%'").all()).results || []) S[r.k.slice(2)] = JSON.parse(r.v);
  const out = [];
  const reels = (g.rounds || []).map((r, i) => i).filter((i) => (g.rounds[i].warTags || []).some((t) => t && t !== "#0"));
  const finies = reels.slice(0, Math.max(0, reels.length - 2));   // les 2 dernières manches (bataille, préparation) ne sont pas finies
  for (const i of finies) for (const wt of g.rounds[i].warTags || []) {
    if (!wt || wt === "#0") continue;
    if (S[wt]) { out.push(S[wt]); continue; }
    if (budget <= 0) continue;
    budget--;
    const w = await coc(env, "/clanwarleagues/wars/" + encodeURIComponent(wt));
    if (!w || w.state !== "warEnded") continue;
    const side = (x, y) => ({ tag: x.tag, name: x.name, stars: x.stars, pct: x.destructionPercentage, exp: Math.round(attenduSide(x, y) * 10) / 10 });
    const v = { r: i + 1, a: side(w.clan, w.opponent), b: side(w.opponent, w.clan) };
    await env.DB.prepare("INSERT OR REPLACE INTO reglages (k, v) VALUES (?, ?)").bind("g:" + wt, JSON.stringify(v)).run();
    out.push(v);
  }
  return out;
}
// classement du groupe (étoiles + 10 par victoire, puis destruction), résultats et facteur de forme d'un clan
function forme(guerres, tag) {
  const T = {};
  for (const w of guerres) for (const [x, y] of [[w.a, w.b], [w.b, w.a]]) {
    const t = T[x.tag] || (T[x.tag] = { pts: 0, pct: 0, obs: 0, exp: 0, res: [] });
    const v = x.stars > y.stars || (x.stars === y.stars && x.pct > y.pct);
    t.pts += x.stars + (v ? 10 : 0); t.pct += x.pct; t.obs += x.stars; t.exp += x.exp;
    t.res.push({ r: w.r, v, s: x.stars, c: y.stars });
  }
  const rang = Object.keys(T).sort((a, b) => T[b].pts - T[a].pts || T[b].pct - T[a].pct).indexOf(tag) + 1;
  const t = T[tag];
  if (!t) return null;
  t.res.sort((a, b) => a.r - b.r);
  return { rang, res: t.res, f: Math.max(0.75, Math.min(1.25, (t.obs + 20) / (t.exp + 20))) };   // 20 étoiles « neutres » pour ne pas sur-réagir à une seule guerre
}
function ligneForme(nom, fo) {
  if (!fo) return null;
  const d = fo.res[fo.res.length - 1];
  return "**" + nom + "** · " + fo.rang + (fo.rang === 1 ? "er" : "e") + " du groupe · manche " + d.r + " : " + (d.v ? "victoire " : "défaite ") + d.s + "★ à " + d.c + "★";
}

// ---------- messages ----------
function message(m, o, fermé) {
  const res = o.res, mvp = o.mvp;
  const e = {
    title: "⚔️ Manche " + m.manche + " · " + m.nomClan + " contre " + m.adversaire, color: JAUNE,
    description: fermé ? "**Paris fermés** : la bataille a commencé." : (m.finProlongee ? "Paris ouverts jusqu'à **" + dateFr(m.fin) + "**." : "Paris ouverts jusqu'au début de la bataille, **" + dateFr(m.fin) + "**."),
    fields: [
      { name: "Résultat de la manche", value: "Victoire de " + m.nomClan + " · **" + fmt(res.v) + "**\nDéfaite · **" + fmt(res.d) + "**", inline: true },
      ...(o.forme ? [{ name: "📊 Forme", value: o.forme }] : []),
      { name: "Meilleur attaquant de " + m.nomClan, value: mvp.slice(0, 5).map((x) => x.name + " · **" + fmt(x.c) + "**").join("\n") + (mvp.length > 5 ? "\n… et les autres dans le menu" : "") },
    ],
    footer: { text: PIED },
  };
  const comps = fermé ? [] : [
    { type: 1, components: [
      { type: 2, style: 3, label: "Victoire · " + fmt(res.v), custom_id: "p|" + m.id + ":res|v" },
      { type: 2, style: 4, label: "Défaite · " + fmt(res.d), custom_id: "p|" + m.id + ":res|d" },
    ] },
    { type: 1, components: [{ type: 3, custom_id: "s|" + m.id + ":mvp", placeholder: "Parier sur le meilleur attaquant", options: mvp.map((x) => ({ label: (x.name + " · " + fmt(x.c)).slice(0, 100), description: "HDV " + x.th, value: x.tag })) }] },
    { type: 1, components: [
      { type: 2, style: 2, label: "Mon solde", custom_id: "solde" },
      { type: 2, style: 2, label: "Classement", custom_id: "classement" },
    ] },
  ];
  return { embeds: [e], components: comps };
}

// ---------- base ----------
async function joueur(env, id, nom, saison) {
  let j = await env.DB.prepare("SELECT * FROM joueurs WHERE id=?").bind(id).first();
  if (!j) {
    await env.DB.prepare("INSERT INTO joueurs (id, nom, saison, solde, paris) VALUES (?,?,?,?,0)").bind(id, nom, saison, DEPART).run();
    return { id, nom, saison, solde: DEPART, paris: 0 };
  }
  if (j.saison !== saison) { // nouvelle ligue : tout le monde repart à égalité
    await env.DB.prepare("UPDATE joueurs SET saison=?, solde=?, paris=0, nom=? WHERE id=?").bind(saison, DEPART, nom, id).run();
    return { id, nom, saison, solde: DEPART, paris: 0 };
  }
  if (nom && j.nom !== nom) await env.DB.prepare("UPDATE joueurs SET nom=? WHERE id=?").bind(nom, id).run();
  return j;
}
const saisonCourante = async (env) => (await env.DB.prepare("SELECT saison FROM marches WHERE saison!='test' ORDER BY saison DESC LIMIT 1").first() || {}).saison || new Date().toISOString().slice(0, 7);

// ---------- cron ----------
export async function cron(env) {
  if (env.PARIS_ACTIF !== "1" || !env.DB || !env.DISCORD_BOT_TOKEN || !env.PARIS_CHANNEL_ID) return;   // interrupteur dans wrangler.toml
  const D = { hp: null, perf: null };   // données du site (héros, historique d'attaques des membres), lues seulement si besoin
  for (const [tag, nomClan] of CLANS.filter((c) => ACTIFS.includes(c[0]))) {
    try { await clanCron(env, tag, nomClan, D); } catch (e) { console.log("paris " + nomClan + " : " + e.message); }
  }
}

async function clanCron(env, tag, nomClan, D) {
  const g = await coc(env, "/clans/" + encodeURIComponent(tag) + "/currentwar/leaguegroup");
  const saison = g && g.season;
  // 1) marchés existants : fermer au début de la bataille, payer à la fin
  const ouverts = (await env.DB.prepare("SELECT * FROM marches WHERE clan=? AND etat!='regle' AND type='res'").bind(tag).all()).results || [];
  const bilans = [];
  for (const m of ouverts) {
    const w = await coc(env, "/clanwarleagues/wars/" + encodeURIComponent(m.war_tag));
    if (!w) continue;
    const o = JSON.parse(m.options);
    const info = { id: m.id.replace(/:res$/, ""), nomClan, adversaire: m.adversaire, manche: m.manche, fin: +m.fin_prep, finProlongee: w.state === "inWar" };
    // message encore ouvert écrit par une ancienne version : on le remet à jour une fois (ex. sans « Étoiles attendues »)
    // manche encore ouverte calculée par une ancienne version : nouvelles cotes pour les prochains paris (les paris déjà placés gardent la leur)
    if (w.state === "preparation" && m.etat === "ouvert" && (o.v || 0) < 6 && g) {
      const n = (await calculer(env, g, w, tag, nomClan, D)).o;
      n.wh = o.wh;
      if (await modifier(env, m.message_id, n, message(info, n, false))) {
        await env.DB.prepare("UPDATE marches SET options=? WHERE id IN (?,?)").bind(JSON.stringify(n), info.id + ":res", info.id + ":mvp").run();
        Object.assign(o, n);
      }
    }
    if (w.state === "inWar" && m.etat === "ouvert") {
      if (Date.now() / 1000 >= +m.fin_prep) {   // clôture : en principe le début de la bataille, sauf prolongation décidée par le staff
        await env.DB.prepare("UPDATE marches SET etat='ferme' WHERE id IN (?,?)").bind(info.id + ":res", info.id + ":mvp").run();
        await modifier(env, m.message_id, o, message(info, o, true));
      } else if (o.finAff === +m.fin_prep && o.txt !== 2) {   // message reposté : nouvelle formulation, modifiée sur place
        o.txt = 2;
        if (await modifier(env, m.message_id, o, message(info, o, false)))
          await env.DB.prepare("UPDATE marches SET options=? WHERE id IN (?,?)").bind(JSON.stringify(o), info.id + ":res", info.id + ":mvp").run();
      } else if (o.finAff !== +m.fin_prep) {
        // prolongation : on attend 10 min après les résultats de la manche d'avant, puis on reposte le message des paris
        // (nouveau message, bien visible) ; l'ancien renvoie vers le nouveau
        const r = await env.DB.prepare("SELECT v FROM reglages WHERE k=?").bind("regle:" + tag).first();
        const t = r ? +r.v : 0;
        if (t && Date.now() / 1000 >= t + 540) {
          const neuf = await poster(env, message(info, o, false));
          if (neuf) {
            const ancien = { embeds: [{ color: JAUNE, description: "⚔️ Manche " + info.manche + " · les paris continuent dans le message plus bas 👇" }], components: [] };
            await modifier(env, m.message_id, o, ancien);
            o.finAff = +m.fin_prep; o.wh = neuf.wh; o.txt = 2;
            await env.DB.prepare("UPDATE marches SET options=?, message_id=? WHERE id IN (?,?)").bind(JSON.stringify(o), neuf.id, info.id + ":res", info.id + ":mvp").run();
          }
        }
      }
    } else if (w.state === "warEnded") {
      const l = await regler(env, info, w, tag, o, m.message_id);
      if (l) bilans.push([l, m.saison]);
    }
  }
  try { await ouvrir(env, g, saison, tag, nomClan, D); } catch (e) { console.log("ouverture " + nomClan + " : " + e.message); }
  for (const [l, sa] of bilans) await bilan(env, l, sa, tag);
  // 3) fin de la ligue : classement final, une seule fois
  if (g && saison && g.state === "ended") await finLigue(env, saison);
}

// historique de guerre d'un clan (journal public, 20 dernières guerres) : étoiles par attaque
async function journal(env, tag) {
  const j = await coc(env, "/clans/" + encodeURIComponent(tag) + "/warlog?limit=30");
  let st = 0, at = 0, v = 0, n = 0;
  for (const w of (j && j.items) || []) {
    if (!["win", "lose", "tie"].includes(w.result) || !w.clan || !w.clan.attacks) continue;   // guerres classiques terminées
    if (n >= 20) break;
    st += w.clan.stars || 0; at += w.clan.attacks; n++;
    if (w.result === "win") v++;
  }
  return n ? { spa: st / at, n, v } : null;
}
async function donneesSite(D) {
  if (D.hp) return;
  D.hp = {}; D.perf = {};
  try { const p = await (await fetch("https://gravaen.pages.dev/data/players.json")).json(); for (const t in p.players || {}) D.hp[t] = p.players[t].hp; } catch (e) {}
  try {
    const f = await (await fetch("https://gravaen.pages.dev/data/fiches.json")).json(), dep = Date.now() / 1000 - 90 * 86400;
    for (const t in f.players || {}) {
      const A = (((f.players[t] || {}).hits || {}).atk || []).filter((x) => x[0] >= dep);
      if (A.length) D.perf[t] = { n: A.length, moy: A.reduce((a, x) => a + x[2], 0) / A.length, tri: A.filter((x) => x[2] === 3).length / A.length };
    }
  } catch (e) {}
}
async function calculer(env, g, w, tag, nomClan, D) {
  await donneesSite(D);
  const us = w.clan.tag === tag ? w.clan : w.opponent, them = w.clan.tag === tag ? w.opponent : w.clan;
  const hEux = await herosDe(env, ordre(them).slice(0, 15));   // héros de l'adversaire
  const manq = ordre(us).filter((x) => D.hp[x.tag] == null);
  const hNous = manq.length ? await herosDe(env, manq) : {};
  const nous = ordre(us).map((x) => ({ tag: x.tag, name: x.name, th: x.townhallLevel, hp: D.hp[x.tag] != null ? D.hp[x.tag] : hNous[x.tag], perf: D.perf[x.tag] }));
  const [jN, jE] = await Promise.all([journal(env, tag), journal(env, them.tag)]);
  const eux = ordre(them).map((x) => ({ tag: x.tag, name: x.name, th: x.townhallLevel, hp: hEux[x.tag], perf: jE ? { n: jE.n, moy: jE.spa } : null }));
  const G = await groupe(env, g, 6);
  const fN = forme(G, tag), fE = forme(G, them.tag);
  // taux de victoires des deux clans (lissé) : léger avantage à celui qui gagne le plus souvent
  let hN = 1, hE = 1;
  if (jN && jE) {
    const pN = (jN.v + 2) / (jN.n + 4), pE = (jE.v + 2) / (jE.n + 4), r = Math.pow(pE / pN, 0.25);
    hE = Math.max(0.9, Math.min(1.1, r)); hN = Math.max(0.9, Math.min(1.1, 1 / r));
  }
  const c = cotes(nous, eux, (fN ? fN.f : 1) * hN, (fE ? fE.f : 1) * hE);
  const lignes = [ligneForme(nomClan, fN), ligneForme(them.name, fE)].filter(Boolean);
  if (jE && jE.n >= 5) lignes.push("**" + them.name + "** · " + jE.v + " victoire" + (jE.v > 1 ? "s" : "") + " sur ses " + jE.n + " dernières guerres");
  // détail gardé en base pour pouvoir expliquer les cotes
  const dbg = { thN: nous.map((x) => x.th), thE: eux.map((x) => x.th), jN, jE, fN: fN && fN.f, fE: fE && fE.f, hN, hE };
  return { them, o: { res: c, mvp: c.mvp, v: 6, dbg, forme: lignes.join("\n") || undefined } };
}

async function ouvrir(env, g, saison, tag, nomClan, D) {
  if (!g || !saison) return;
  // 2) nouvelle manche en préparation : on ouvre les paris
  const rounds = (g.rounds || []).map((r, i) => ({ i, tags: (r.warTags || []).filter((t) => t && t !== "#0") })).filter((r) => r.tags.length);
  const last = rounds[rounds.length - 1];
  if (last) {
    const id = saison + ":" + tag + ":" + (last.i + 1);
    const deja = (await env.DB.prepare("SELECT id FROM marches WHERE id=?").bind(id + ":res").first())
      || (await env.DB.prepare("SELECT id FROM marches WHERE clan=? AND type='res' AND etat='ouvert'").bind(tag).first());   // une seule manche ouverte à la fois
    if (!deja) {
      for (const wt of last.tags) {
        const w = await coc(env, "/clanwarleagues/wars/" + encodeURIComponent(wt));
        if (!w || (w.clan.tag !== tag && w.opponent.tag !== tag)) continue;
        if (w.state !== "preparation") break;   // déjà commencée : trop tard pour parier
        const { them, o } = await calculer(env, g, w, tag, nomClan, D);
        const info = { id, nomClan, adversaire: them.name, manche: last.i + 1, fin: unix(w.startTime) };
        const msg = await poster(env, message(info, o, false));
        if (!msg) return;
        o.wh = msg.wh;
        const ins = "INSERT INTO marches (id, saison, clan, manche, war_tag, type, etat, options, adversaire, message_id, fin_prep) VALUES (?,?,?,?,?,?,?,?,?,?,?)";
        await env.DB.batch([
          env.DB.prepare(ins).bind(id + ":res", saison, tag, last.i + 1, wt, "res", "ouvert", JSON.stringify(o), them.name, msg.id, String(info.fin)),
          env.DB.prepare(ins).bind(id + ":mvp", saison, tag, last.i + 1, wt, "mvp", "ouvert", JSON.stringify(o), them.name, msg.id, String(info.fin)),
        ]);
        break;
      }
    }
  }
}

async function regler(env, info, w, tag, o, messageId, salon) {
  if (!salon) await env.DB.prepare("INSERT OR REPLACE INTO reglages (k, v) VALUES (?, ?)").bind("regle:" + tag, String(Math.floor(Date.now() / 1000))).run();
  const us = w.clan.tag === tag ? w.clan : w.opponent, them = w.clan.tag === tag ? w.opponent : w.clan;
  const gagne = us.stars > them.stars || (us.stars === them.stars && us.destructionPercentage > them.destructionPercentage);
  const nul = us.stars === them.stars && us.destructionPercentage === them.destructionPercentage;
  // meilleur attaquant : le plus d'étoiles, puis la plus forte destruction (les ex aequo gagnent tous)
  let best = [], bk = -1;
  for (const x of us.members || []) for (const a of x.attacks || []) {
    const k = a.stars * 1000 + a.destructionPercentage;
    if (k > bk) { bk = k; best = [x.tag]; } else if (k === bk && !best.includes(x.tag)) best.push(x.tag);
  }
  const bets = (await env.DB.prepare("SELECT * FROM paris WHERE marche IN (?,?) AND gain IS NULL").bind(info.id + ":res", info.id + ":mvp").all()).results || [];
  const q = [];
  let gagnants = 0;
  for (const b of bets) {
    const res = b.marche.endsWith(":res");
    const ok = res ? (nul ? null : (b.option === "v") === gagne) : best.includes(b.option);
    // égalité parfaite : mise rendue ; meilleurs attaquants ex aequo : gain partagé (règle du « dead heat » des bookmakers)
    const gain = ok === null ? b.mise : ok ? Math.round(b.mise * b.cote / (res ? 1 : best.length)) : 0;
    if (ok) gagnants++;
    q.push(env.DB.prepare("UPDATE paris SET gain=? WHERE id=?").bind(gain, b.id));
    if (gain) q.push(env.DB.prepare("UPDATE joueurs SET solde=solde+? WHERE id=?").bind(gain, b.joueur));
  }
  const noms = best.map((t) => ((us.members || []).find((x) => x.tag === t) || {}).name).filter(Boolean);
  const resultat = (nul ? "Égalité parfaite" : gagne ? "Victoire de " + info.nomClan : "Défaite de " + info.nomClan) + " · " + us.stars + "★ à " + them.stars + "★";
  q.push(env.DB.prepare("UPDATE marches SET etat='regle', resultat=? WHERE id IN (?,?)").bind(JSON.stringify({ resultat, best: noms }), info.id + ":res", info.id + ":mvp"));
  for (let i = 0; i < q.length; i += 50) await env.DB.batch(q.slice(i, i + 50));
  const msg = message(info, o, true);
  msg.embeds[0].description = "**" + resultat + "**\nMeilleur attaquant : **" + (noms.join(", ") || "—") + "**\n" + bets.length + " pari" + (bets.length > 1 ? "s" : "") + ", " + gagnants + " gagnant" + (gagnants > 1 ? "s" : "") + ".";
  await modifier(env, messageId, o, msg, salon);
  if (!bets.length) return null;
  // bilan public : gains nets par parieur sur la manche (gains − mises), les 3 meilleurs, sans ping
  const net = {};
  for (const b of bets) {
    const res = b.marche.endsWith(":res");
    const ok = res ? (nul ? null : (b.option === "v") === gagne) : best.includes(b.option);
    const gain = ok === null ? b.mise : ok ? Math.round(b.mise * b.cote / (res ? 1 : best.length)) : 0;
    net[b.joueur] = (net[b.joueur] || 0) + gain - b.mise;
  }
  const ids = Object.keys(net), top = ids.filter((k) => net[k] > 0).sort((a, b) => net[b] - net[a]).slice(0, ids.length >= 5 ? 3 : 1);   // peu de parieurs : seulement le plus gros gain
  // l'organisateur seul deux manches de suite : pas de bilan public (la première fois, ça passe)
  if (!salon) {
    const seul = ids.length === 1 && ids[0] === ORGA;
    const k = "seul:" + tag, avant = +(((await env.DB.prepare("SELECT v FROM reglages WHERE k=?").bind(k).first()) || {}).v || 0);
    await env.DB.prepare("INSERT OR REPLACE INTO reglages (k, v) VALUES (?, ?)").bind(k, String(seul ? avant + 1 : 0)).run();
    if (seul && avant >= 1) return null;
  }
  const nomDe = async (id) => ((await env.DB.prepare("SELECT nom FROM joueurs WHERE id=?").bind(id).first()) || {}).nom || "?";
  const lignes = ["🎯 **Manche " + info.manche + " terminée** · " + (nul ? "Égalité parfaite" : (gagne ? "Victoire" : "Défaite") + " de " + info.nomClan) + ", " + us.stars + "★ à " + them.stars + "★"];
  const nG = ids.filter((k) => net[k] > 0).length;
  if (ids.length >= 5) lignes.push(ids.length + " parieurs, " + nG + " gagnant" + (nG > 1 ? "s" : ""));
  if (top.length) lignes.push((top.length > 1 ? "Meilleurs gains : " : "Meilleur gain : ") + (await Promise.all(top.map(async (k) => (await nomDe(k)) + " +" + net[k].toLocaleString("fr-FR")))).join(" · "));
  else lignes.push("Personne n'a vu juste cette fois !");
  lignes.n = ids.length;
  return lignes;
}

// bilan posté après l'ouverture de la manche suivante, pour finir sur le prochain rendez-vous
async function bilan(env, lignes, saison, tag, salon) {
  const lead = await env.DB.prepare("SELECT nom, solde FROM joueurs WHERE saison=? AND paris>0 ORDER BY solde DESC LIMIT 1").bind(saison).first();
  if (lead && lignes.n >= 5) lignes.push("🏆 En tête : " + lead.nom + " · " + lead.solde.toLocaleString("fr-FR") + " jetons");
  const next = await env.DB.prepare("SELECT manche, fin_prep FROM marches WHERE saison=? AND clan=? AND type='res' AND etat='ouvert' ORDER BY manche DESC LIMIT 1").bind(saison, tag).first();
  if (next) lignes.push("🎲 Paris de la manche " + next.manche + " ouverts jusqu'à " + dateFr(+next.fin_prep));
  await poster(env, { content: lignes.join("\n"), allowed_mentions: { parse: [] } }, salon);
}

async function finLigue(env, saison) {
  const k = "fin:" + saison;
  if (await env.DB.prepare("SELECT id FROM marches WHERE id=?").bind(k).first()) return;
  const restants = await env.DB.prepare("SELECT COUNT(*) n FROM marches WHERE saison=? AND type='res' AND etat!='regle'").bind(saison).first();
  if (restants && restants.n) return;
  // départage : le plus de jetons, puis le plus de paris gagnés, puis le premier à avoir parié dans la ligue
  const top = (await env.DB.prepare("SELECT j.*, (SELECT COUNT(*) FROM paris p JOIN marches m ON m.id=p.marche WHERE p.joueur=j.id AND m.saison=j.saison AND p.gain>p.mise) AS gagnes, (SELECT MIN(p.ts) FROM paris p JOIN marches m ON m.id=p.marche WHERE p.joueur=j.id AND m.saison=j.saison) AS premier FROM joueurs j WHERE j.saison=? AND j.paris>=? ORDER BY j.solde DESC, gagnes DESC, premier ASC LIMIT 10").bind(saison, MIN_PARIS_CLASSEMENT).all()).results || [];
  await env.DB.prepare("INSERT INTO marches (id, saison, type, etat) VALUES (?,?,'fin','regle')").bind(k, saison).run();
  if (!top.length) return;
  await poster(env, {
    content: "🏆 <@" + top[0].id + "> remporte les paris de la ligue !\nLe **bonus de ligue** revient au mieux classé des membres de Gravaen 1 ou 2.",
    allowed_mentions: { users: [top[0].id] },
    embeds: [{ title: "Classement final des paris · ligue " + saison, color: JAUNE, description: top.map((j, i) => (i + 1) + ". <@" + j.id + "> · **" + j.solde.toLocaleString("fr-FR") + "** jetons").join("\n"), footer: { text: "Au moins " + MIN_PARIS_CLASSEMENT + " paris pour être classé · " + PIED } }],
  });
}

// ---------- interactions Discord ----------
async function verifie(req, env) {
  const sig = req.headers.get("X-Signature-Ed25519"), ts = req.headers.get("X-Signature-Timestamp");
  const body = await req.text();
  if (!sig || !ts || !env.DISCORD_PUBLIC_KEY) return null;
  const hex = (h) => new Uint8Array(h.match(/../g).map((x) => parseInt(x, 16)));
  try {
    const key = await crypto.subtle.importKey("raw", hex(env.DISCORD_PUBLIC_KEY), { name: "Ed25519" }, false, ["verify"]);
    const ok = await crypto.subtle.verify("Ed25519", key, hex(sig), new TextEncoder().encode(ts + body));
    return ok ? JSON.parse(body) : null;
  } catch (e) { return null; }
}
const rep = (o) => new Response(JSON.stringify(o), { headers: { "Content-Type": "application/json" } });
const prive = (content, embeds) => rep({ type: 4, data: { content, embeds, flags: 64 } });

export async function interactions(req, env) {
  const it = await verifie(req, env);
  if (!it) return new Response("signature invalide", { status: 401 });
  if (it.type === 1) return rep({ type: 1 });   // PING de Discord
  if (env.PARIS_ACTIF !== "1") return prive("Les paris de la ligue sont terminés. Merci d'avoir joué ! 🎲");   // paris arrêtés
  const u = (it.member && it.member.user) || it.user || {};
  const nom = u.global_name || u.username || "?";
  const id = (it.data && it.data.custom_id) || "";
  const saison = await saisonCourante(env);

  if (id === "solde") {
    const j = await joueur(env, u.id, nom, saison);
    const enc = (await env.DB.prepare("SELECT p.mise, p.cote, p.option, m.type, m.adversaire, m.options FROM paris p JOIN marches m ON m.id=p.marche WHERE p.joueur=? AND p.gain IS NULL").bind(u.id).all()).results || [];
    const lab = (b) => b.type === "res" ? (b.option === "v" ? "Victoire" : "Défaite") + " contre " + b.adversaire : "Meilleur attaquant : " + ((JSON.parse(b.options).mvp.find((x) => x.tag === b.option) || {}).name || "?");
    return prive("Tu as **" + j.solde.toLocaleString("fr-FR") + "** jetons." + (enc.length ? "\nEn cours :\n" + enc.map((b) => "• " + lab(b) + " · " + b.mise + " à " + fmt(b.cote)).join("\n") : ""));
  }
  if (id === "classement") {
    const top = (await env.DB.prepare("SELECT * FROM joueurs WHERE saison=? ORDER BY solde DESC LIMIT 10").bind(saison).all()).results || [];
    return prive(null, [{ title: "Classement des paris", color: JAUNE, description: top.map((j, i) => (i + 1) + ". " + j.nom + " · **" + j.solde.toLocaleString("fr-FR") + "**" + (j.paris < MIN_PARIS_CLASSEMENT ? " _(" + j.paris + "/" + MIN_PARIS_CLASSEMENT + " paris)_" : "")).join("\n") || "Personne n'a encore parié.", footer: { text: "Au moins " + MIN_PARIS_CLASSEMENT + " paris pour gagner la ligue" } }]);
  }
  // clic sur un pari (bouton ou menu) : on demande la mise
  if (id.startsWith("p|") || id.startsWith("s|")) {
    const [, marche, opt0] = id.split("|");
    const opt = id.startsWith("s|") ? it.data.values[0] : opt0;
    const m = await env.DB.prepare("SELECT * FROM marches WHERE id=?").bind(marche).first();
    if (!m || m.etat !== "ouvert" || Date.now() / 1000 >= +m.fin_prep) return prive("Les paris de cette manche sont fermés.");
    const j = await joueur(env, u.id, nom, m.saison);
    if (j.solde < MISE_MIN) return prive("Il te reste " + j.solde + " jetons : pas assez pour parier (minimum " + MISE_MIN + ").");
    const o = JSON.parse(m.options);
    const lab = m.type === "res" ? (opt === "v" ? "Victoire de " + (CLANS.find((c) => c[0] === m.clan) || [, ""])[1] : "Défaite") : "Meilleur attaquant : " + ((o.mvp.find((x) => x.tag === opt) || {}).name || "?");
    return rep({ type: 9, data: { custom_id: "m|" + marche + "|" + opt, title: lab.slice(0, 45), components: [{ type: 1, components: [{ type: 4, custom_id: "mise", label: "Ta mise (tu as " + j.solde + " jetons)", style: 1, min_length: 1, max_length: 7, placeholder: String(Math.min(100, j.solde)), required: true }] }] } });
  }
  // validation de la mise
  if (id.startsWith("m|")) {
    const [, marche, opt] = id.split("|");
    const mise = parseInt(String(((it.data.components || [])[0] || {}).components?.[0]?.value || "").replace(/\D/g, ""), 10);
    const m = await env.DB.prepare("SELECT * FROM marches WHERE id=?").bind(marche).first();
    if (!m || m.etat !== "ouvert" || Date.now() / 1000 >= +m.fin_prep) return prive("Trop tard : les paris de cette manche sont fermés.");
    if (!(mise >= MISE_MIN)) return prive("La mise minimum est de " + MISE_MIN + " jetons.");
    await joueur(env, u.id, nom, m.saison);
    const o = JSON.parse(m.options);
    const c = m.type === "res" ? o.res[opt] : (o.mvp.find((x) => x.tag === opt) || {}).c;
    if (!c) return prive("Pari introuvable.");
    const r = await env.DB.prepare("UPDATE joueurs SET solde=solde-?, paris=paris+1 WHERE id=? AND solde>=?").bind(mise, u.id, mise).run();
    if (!r.meta || !r.meta.changes) return prive("Tu n'as pas assez de jetons pour miser " + mise + ".");
    await env.DB.prepare("INSERT INTO paris (joueur, marche, option, mise, cote, ts) VALUES (?,?,?,?,?,?)").bind(u.id, marche, opt, mise, c, new Date().toISOString()).run();
    const j = await env.DB.prepare("SELECT solde FROM joueurs WHERE id=?").bind(u.id).first();
    return prive("Pari enregistré : **" + mise + "** jetons à **" + fmt(c) + "**, gain possible **" + Math.round(mise * c).toLocaleString("fr-FR") + "**. Il te reste " + j.solde.toLocaleString("fr-FR") + " jetons.");
  }
  return prive("Action inconnue.");
}

// ---------- test (lien protégé par STATS_KEY) ----------
// ?user=ID : le bot envoie en MP à cet utilisateur les paris d'une fausse manche, avec la vraie compo de Gravaen 1 ;
// ?user=ID&fin=1 : règle la fausse manche (victoire 38★ à 33★) et met à jour le message ; ?reset=1 : efface tout le test.
export async function test(env, url) {
  if (!env.DB || !env.DISCORD_BOT_TOKEN) return "Bot ou base pas configurés.";
  const user = String(url.searchParams.get("user") || "").replace(/\D/g, "");
  if (url.searchParams.get("reset")) {
    await env.DB.batch([env.DB.prepare("DELETE FROM paris WHERE marche LIKE 'test:%'"), env.DB.prepare("DELETE FROM marches WHERE saison='test'"), env.DB.prepare("DELETE FROM joueurs WHERE saison='test'")]);
    return "Test effacé.";
  }
  if (!user) return "Ajoute &user=TON_IDENTIFIANT à l'adresse.";
  const ch = await discord(env, "POST", "/users/@me/channels", { recipient_id: user });
  if (!ch) return "Impossible d'ouvrir le MP (bot pas sur le serveur, ou MP fermés).";
  const id = "test:" + user, info = { id, nomClan: "Gravaen 1", adversaire: "Les Vikings (test)", manche: 1, fin: Math.floor(Date.now() / 1000) + 3600 };
  const m = await env.DB.prepare("SELECT * FROM marches WHERE id=?").bind(id + ":res").first();
  if (url.searchParams.get("fin")) {
    if (!m) return "Pas de manche de test en cours.";
    const o = JSON.parse(m.options);
    const best = o.mvp[0];
    const w = { state: "warEnded", clan: { tag: "#T", stars: 38, destructionPercentage: 92, members: o.mvp.map((x) => ({ tag: x.tag, name: x.name, attacks: [{ stars: x.tag === best.tag ? 3 : 2, destructionPercentage: x.tag === best.tag ? 100 : 80 }] })) }, opponent: { tag: "#O", stars: 33, destructionPercentage: 85 } };
    const l = await regler(env, { ...info, fin: +m.fin_prep }, w, "#T", o, m.message_id, ch.id);
    if (l) await bilan(env, l, "test", "#2C0CVRCPV", ch.id);
    return "Manche de test réglée : regarde le message dans tes MP.";
  }
  if (m) return "Une manche de test est déjà ouverte dans tes MP. Ajoute &fin=1 pour la régler, ou &reset=1 pour tout effacer.";
  let P = {};
  try { P = (await (await fetch("https://gravaen.pages.dev/data/players.json")).json()).players || {}; } catch (e) {}
  const nous = Object.keys(P).filter((t) => P[t].c === "main").map((t) => ({ tag: t, name: P[t].n, th: P[t].th || 15, hp: P[t].hp })).sort((a, b) => b.th - a.th).slice(0, 15);
  if (nous.length < 5) return "Compo de Gravaen 1 introuvable.";
  const eux = nous.map((x, i) => ({ tag: "#V" + i, name: "V" + i, th: Math.max(10, x.th - (i % 4 === 1 ? 1 : 0)), hp: null }));
  const c = cotes(nous, eux), o = { res: c, mvp: c.mvp };
  const msg = await discord(env, "POST", "/channels/" + ch.id + "/messages", message(info, o, false));
  if (!msg) return "Envoi du MP impossible.";
  const ins = "INSERT INTO marches (id, saison, clan, manche, war_tag, type, etat, options, adversaire, message_id, fin_prep) VALUES (?,?,?,?,?,?,?,?,?,?,?)";
  await env.DB.batch([
    env.DB.prepare(ins).bind(id + ":res", "test", "#2C0CVRCPV", 1, "test", "res", "ouvert", JSON.stringify(o), info.adversaire, msg.id, String(info.fin)),
    env.DB.prepare(ins).bind(id + ":mvp", "test", "#2C0CVRCPV", 1, "test", "mvp", "ouvert", JSON.stringify(o), info.adversaire, msg.id, String(info.fin)),
  ]);
  return "Message de test envoyé dans tes MP. Les boutons marchent une fois l'adresse des interactions réglée dans le portail Discord.";
}
