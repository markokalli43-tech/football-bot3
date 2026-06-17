#!/usr/bin/env python3
"""
Jalgpalli Ennustus Telegram Bot — V2 PRO
ESPN + Odds API + Poissoni mudel + H2H + Vorm + Vigastused + Groq AI
"""

import os
import math
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.constants import ParseMode

# ══════════════════════════════════════════════════════════════
# KONFIGURATSIOON
# ══════════════════════════════════════════════════════════════

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "8808987324:AAHHd0PhZQG4C0Wa_BG76dGoTLjLjlhlLws")
GROQ_API_KEY       = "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"
ODDS_API_KEY       = "b88ee2f550d84d79cb66c1c45e0843ea"

client = Groq(api_key=GROQ_API_KEY)

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
ESPN_V2   = "https://site.api.espn.com/apis/v2/sports/soccer"
HEADERS   = {"User-Agent": "Mozilla/5.0"}

LEAGUES = {
    "MM": "fifa.world", "WC": "fifa.world",
    "EM": "uefa.euro",  "EURO": "uefa.euro",
    "NL": "uefa.nations", "NATIONS": "uefa.nations",
    "CL": "uefa.champions", "UCL": "uefa.champions",
    "EL": "uefa.europa",    "UEL": "uefa.europa",
    "PL": "eng.1", "EPL": "eng.1", "PREMIER": "eng.1",
    "BUNDES": "ger.1", "BUNDESLIGA": "ger.1",
    "LALIGA": "esp.1",
    "SERIEA": "ita.1",
    "LIGUE1": "fra.1",
    "EREDIVISIE": "ned.1",
}

LEAGUE_NAMES = {
    "fifa.world": "🌍 FIFA MM 2026",
    "uefa.euro": "🇪🇺 Euroopa Meistrivõistlused",
    "uefa.nations": "🏆 Rahvuste Liiga",
    "uefa.champions": "⭐ Meistrite Liiga",
    "uefa.europa": "🟠 Euroopa Liiga",
    "eng.1": "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Premier League",
    "ger.1": "🇩🇪 Bundesliga",
    "esp.1": "🇪🇸 La Liga",
    "ita.1": "🇮🇹 Serie A",
    "fra.1": "🇫🇷 Ligue 1",
    "ned.1": "🇳🇱 Eredivisie",
}

ODDS_SPORTS = {
    "fifa.world": "soccer_fifa_world_cup",
    "uefa.euro": "soccer_uefa_european_championship",
    "uefa.nations": "soccer_uefa_nations_league",
    "uefa.champions": "soccer_uefa_champs_league",
    "uefa.europa": "soccer_uefa_europa_league",
    "eng.1": "soccer_epl",
    "ger.1": "soccer_germany_bundesliga",
    "esp.1": "soccer_spain_la_liga",
    "ita.1": "soccer_italy_serie_a",
    "fra.1": "soccer_france_ligue_one",
}

# Liiga keskmised väravad (Poissoni mudeli jaoks)
LEAGUE_AVG_GOALS = {
    "fifa.world": 2.6,
    "uefa.champions": 2.8,
    "eng.1": 2.7,
    "ger.1": 3.1,
    "esp.1": 2.6,
    "ita.1": 2.5,
    "fra.1": 2.7,
    "default": 2.6,
}


# ══════════════════════════════════════════════════════════════
# POISSONI MUDEL — TÄPNE SKOORI ENNUSTUS
# ══════════════════════════════════════════════════════════════

def poisson_prob(lam: float, k: int) -> float:
    """Poissoni tõenäosus: P(X=k) kus X~Poisson(lambda)"""
    if lam <= 0:
        return 0.0
    return (lam ** k) * math.exp(-lam) / math.factorial(k)


def poisson_match(home_avg_scored, home_avg_conceded,
                  away_avg_scored, away_avg_conceded,
                  league_avg=2.6, max_goals=6):
    """
    Arvutab Poissoni jaotuse põhjal iga skoori tõenäosuse.
    Tagastab: (home_win%, draw%, away_win%, top_scores_list)
    """
    # Oodatavad väravad (lambda)
    lam_home = home_avg_scored * away_avg_conceded / league_avg
    lam_away = away_avg_scored * home_avg_conceded / league_avg

    # Piira mõistliku vahemikuga
    lam_home = max(0.3, min(lam_home, 5.0))
    lam_away = max(0.3, min(lam_away, 5.0))

    # Maatriks kõigi skooride tõenäosustega
    matrix = {}
    home_win = draw = away_win = 0.0
    top_scores = []

    for h in range(max_goals + 1):
        for a in range(max_goals + 1):
            p = poisson_prob(lam_home, h) * poisson_prob(lam_away, a)
            matrix[(h, a)] = p
            top_scores.append((h, a, p))
            if h > a:
                home_win += p
            elif h == a:
                draw += p
            else:
                away_win += p

    top_scores.sort(key=lambda x: x[2], reverse=True)
    top5 = top_scores[:5]

    return {
        "home_win_pct": round(home_win * 100, 1),
        "draw_pct": round(draw * 100, 1),
        "away_win_pct": round(away_win * 100, 1),
        "lam_home": round(lam_home, 2),
        "lam_away": round(lam_away, 2),
        "top_scores": [(h, a, round(p * 100, 1)) for h, a, p in top5],
    }


# ══════════════════════════════════════════════════════════════
# ESPN — MEESKONNA ID
# ══════════════════════════════════════════════════════════════

def find_espn_team(team_name: str, league_code: str):
    """Leiab ESPN meeskonna ID ja nime."""
    team_l = team_name.lower()
    try_leagues = [league_code] + [lc for lc in ["fifa.world", "uefa.nations", "eng.1", "esp.1", "ger.1", "ita.1"] if lc != league_code]

    for lc in try_leagues:
        try:
            r = requests.get(f"{ESPN_BASE}/{lc}/teams", headers=HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            sports = r.json().get("sports", [])
            teams = []
            for sp in sports:
                for lg in sp.get("leagues", []):
                    teams.extend(lg.get("teams", []))

            for t in teams:
                ti = t.get("team", {})
                name = ti.get("displayName", "").lower()
                short = ti.get("shortDisplayName", "").lower()
                abbr = ti.get("abbreviation", "").lower()
                if team_l == name or team_l == short or team_l == abbr:
                    return ti.get("id"), ti.get("displayName"), lc
                words = [w for w in team_l.split() if len(w) > 3]
                if words and any(w in name for w in words):
                    return ti.get("id"), ti.get("displayName"), lc
        except Exception:
            continue
    return None, team_name, league_code


# ══════════════════════════════════════════════════════════════
# ESPN — VORM (viimased 5 mängu)
# ══════════════════════════════════════════════════════════════

def get_team_form(team_id: str, league_code: str, limit=5):
    """
    Tõmbab meeskonna viimased mängud.
    Tagastab: {"form": "VVKVI", "avg_scored": 1.4, "avg_conceded": 0.8, "results": [...]}
    """
    try:
        r = requests.get(
            f"{ESPN_BASE}/{league_code}/teams/{team_id}/schedule",
            headers=HEADERS, timeout=10
        )
        if r.status_code != 200:
            return {}

        events = r.json().get("events", [])
        completed = [e for e in events if e.get("competitions", [{}])[0].get("status", {}).get("type", {}).get("completed", False)]
        recent = completed[-limit:]

        form_str = ""
        results = []
        goals_scored = []
        goals_conceded = []

        for e in recent:
            comp = e.get("competitions", [{}])[0]
            competitors = comp.get("competitors", [])
            my_team = next((c for c in competitors if str(c.get("id")) == str(team_id)), None)
            opp = next((c for c in competitors if str(c.get("id")) != str(team_id)), None)
            if not my_team or not opp:
                continue

            try:
                my_score = int(my_team.get("score", 0) or 0)
                opp_score = int(opp.get("score", 0) or 0)
            except Exception:
                continue

            goals_scored.append(my_score)
            goals_conceded.append(opp_score)

            if my_score > opp_score:
                form_str += "V"
                result_icon = "✅"
            elif my_score == opp_score:
                form_str += "I"
                result_icon = "🟡"
            else:
                form_str += "K"
                result_icon = "❌"

            opp_name = opp.get("team", {}).get("displayName", "?")
            date_str = e.get("date", "")[:10]
            results.append(f"{result_icon} {my_score}:{opp_score} vs {opp_name} ({date_str})")

        return {
            "form": form_str,
            "avg_scored": round(sum(goals_scored) / len(goals_scored), 2) if goals_scored else 1.3,
            "avg_conceded": round(sum(goals_conceded) / len(goals_conceded), 2) if goals_conceded else 1.0,
            "results": results,
        }
    except Exception:
        return {}


# ══════════════════════════════════════════════════════════════
# ESPN — H2H (pea-pea statistika)
# ══════════════════════════════════════════════════════════════

def get_h2h(home_id: str, away_id: str, league_code: str, limit=10):
    """Leiab viimased omavahelised mängud."""
    try:
        r = requests.get(
            f"{ESPN_BASE}/{league_code}/teams/{home_id}/schedule",
            headers=HEADERS, timeout=10
        )
        if r.status_code != 200:
            return {}

        events = r.json().get("events", [])
        h2h_events = []

        for e in events:
            comp = e.get("competitions", [{}])[0]
            if not comp.get("status", {}).get("type", {}).get("completed", False):
                continue
            competitor_ids = [str(c.get("id")) for c in comp.get("competitors", [])]
            if str(away_id) in competitor_ids:
                h2h_events.append(e)

        h2h_events = h2h_events[-limit:]
        home_wins = draws = away_wins = 0
        results = []

        for e in h2h_events:
            comp = e.get("competitions", [{}])[0]
            competitors = comp.get("competitors", [])
            home_c = next((c for c in competitors if str(c.get("id")) == str(home_id)), None)
            away_c = next((c for c in competitors if str(c.get("id")) == str(away_id)), None)
            if not home_c or not away_c:
                continue
            try:
                hs = int(home_c.get("score", 0) or 0)
                as_ = int(away_c.get("score", 0) or 0)
            except Exception:
                continue

            date_str = e.get("date", "")[:10]
            if hs > as_:
                home_wins += 1
                results.append(f"✅ {hs}:{as_} ({date_str})")
            elif hs == as_:
                draws += 1
                results.append(f"🟡 {hs}:{as_} ({date_str})")
            else:
                away_wins += 1
                results.append(f"❌ {hs}:{as_} ({date_str})")

        total = home_wins + draws + away_wins
        return {
            "home_wins": home_wins,
            "draws": draws,
            "away_wins": away_wins,
            "total": total,
            "results": results[-5:],
        }
    except Exception:
        return {}


# ══════════════════════════════════════════════════════════════
# ESPN — VIGASTUSED
# ══════════════════════════════════════════════════════════════

def get_injuries(team_id: str, league_code: str):
    """Tõmbab meeskonna vigastuste nimekirja ESPN-ist."""
    try:
        r = requests.get(
            f"{ESPN_BASE}/{league_code}/teams/{team_id}",
            params={"enable": "injuries"},
            headers=HEADERS, timeout=8
        )
        if r.status_code != 200:
            return []
        team_data = r.json().get("team", {})
        injuries = team_data.get("injuries", [])
        result = []
        for inj in injuries[:5]:
            athlete = inj.get("athlete", {})
            name = athlete.get("displayName", "?")
            status = inj.get("status", "Vigastatud")
            pos = athlete.get("position", {}).get("abbreviation", "")
            result.append(f"{name} ({pos}) — {status}")
        return result
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════
# ESPN — UUDISED
# ══════════════════════════════════════════════════════════════

def get_team_news(team_name: str, league_code: str = "fifa.world"):
    """Tõmbab meeskonna uudised ESPN-ist."""
    articles = []
    team_l = team_name.lower()

    for lc in [league_code, "fifa.world"]:
        try:
            r = requests.get(f"{ESPN_BASE}/{lc}/news", headers=HEADERS, timeout=8)
            if r.status_code == 200:
                for a in r.json().get("articles", []):
                    headline = a.get("headline", "") or a.get("title", "")
                    words = [w for w in team_l.split() if len(w) > 3]
                    if words and any(w in headline.lower() for w in words):
                        articles.append({
                            "title": headline[:110],
                            "date": (a.get("published", "") or "")[:10]
                        })
        except Exception:
            pass
        if articles:
            break

    return articles[:4]


# ══════════════════════════════════════════════════════════════
# ESPN — KOOSSEIS
# ══════════════════════════════════════════════════════════════

def get_team_roster(team_id: str, league_code: str, team_name: str):
    """Tõmbab meeskonna tähtmängijad."""
    try:
        r = requests.get(
            f"{ESPN_BASE}/{league_code}/teams/{team_id}/roster",
            headers=HEADERS, timeout=8
        )
        if r.status_code != 200:
            return "N/A"

        athletes = r.json().get("athletes", [])
        flat = []
        if isinstance(athletes, list):
            for item in athletes:
                if isinstance(item, dict) and "items" in item:
                    flat.extend(item["items"])
                elif isinstance(item, dict) and "displayName" in item:
                    flat.append(item)

        forwards = [a for a in flat if any(
            kw in (a.get("position", {}).get("name", "") or "").lower()
            for kw in ["forward", "attacker", "striker", "winger"]
        )]
        if not forwards:
            forwards = flat[:4]

        names = [a.get("displayName", a.get("fullName", "")) for a in forwards[:4]
                 if a.get("displayName") or a.get("fullName")]
        return ", ".join(names) if names else "N/A"
    except Exception:
        return "N/A"


# ══════════════════════════════════════════════════════════════
# ESPN — MÄNGUD
# ══════════════════════════════════════════════════════════════

def _parse_matches(events):
    matches = []
    for e in events:
        comp = e.get("competitions", [{}])[0]
        competitors = comp.get("competitors", [])
        if len(competitors) < 2:
            continue
        home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
        away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
        status = e.get("status", {}).get("type", {})
        date_str = e.get("date", "")
        try:
            dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            date_fmt = dt.strftime("%d.%m %H:%M")
        except Exception:
            date_fmt = date_str[:10]
        matches.append({
            "id": e.get("id"),
            "home": home.get("team", {}).get("displayName", "?"),
            "away": away.get("team", {}).get("displayName", "?"),
            "home_id": home.get("id"),
            "away_id": away.get("id"),
            "date": date_fmt,
            "score_home": home.get("score", "-"),
            "score_away": away.get("score", "-"),
            "completed": status.get("completed", False),
            "in_progress": status.get("name", "") == "STATUS_IN_PROGRESS",
            "venue": comp.get("venue", {}).get("fullName", ""),
        })
    return matches


def get_today_matches(league_code):
    try:
        today = datetime.now(timezone.utc).strftime("%Y%m%d")
        r = requests.get(f"{ESPN_BASE}/{league_code}/scoreboard?dates={today}", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        return _parse_matches(r.json().get("events", []))
    except Exception:
        return []


def get_upcoming_matches(league_code, limit=8):
    try:
        r = requests.get(f"{ESPN_BASE}/{league_code}/scoreboard", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        return _parse_matches(r.json().get("events", [])[:limit])
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════
# ESPN — SEIS / TABEL
# ══════════════════════════════════════════════════════════════

def get_standings(league_code):
    try:
        r = requests.get(f"{ESPN_V2}/{league_code}/standings", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        data = r.json()
        standings = []
        groups = data.get("children", [data])
        for group in groups:
            entries = group.get("standings", {}).get("entries", [])
            group_name = group.get("name", "")
            for entry in entries:
                stats = {s["name"]: s.get("displayValue", s.get("value", 0))
                         for s in entry.get("stats", [])}
                standings.append({
                    "team": entry.get("team", {}).get("displayName", "?"),
                    "team_id": entry.get("team", {}).get("id"),
                    "group": group_name,
                    "played":  stats.get("gamesPlayed", stats.get("played", 0)),
                    "wins":    stats.get("wins", 0),
                    "draws":   stats.get("ties", stats.get("draws", 0)),
                    "losses":  stats.get("losses", 0),
                    "gd":      stats.get("pointDifferential", stats.get("goalDifference", 0)),
                    "points":  stats.get("points", 0),
                    "scored":  stats.get("pointsFor", stats.get("goalsFor", 0)),
                    "conceded": stats.get("pointsAgainst", stats.get("goalsAgainst", 0)),
                })
        return standings
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════
# THE ODDS API
# ══════════════════════════════════════════════════════════════

def get_odds(home: str, away: str, league_code: str = ""):
    sport = ODDS_SPORTS.get(league_code, "soccer_epl")
    try:
        r = requests.get(
            f"https://api.the-odds-api.com/v4/sports/{sport}/odds",
            params={"apiKey": ODDS_API_KEY, "regions": "eu", "markets": "h2h,totals", "oddsFormat": "decimal"},
            timeout=10
        )
        if r.status_code != 200:
            return {}

        home_l = home.lower()
        away_l = away.lower()

        def name_match(api_name, query):
            api_l = api_name.lower()
            words = [w for w in query.split() if len(w) > 3]
            return any(w in api_l for w in words) or any(w in query for w in api_l.split() if len(w) > 3)

        for event in r.json():
            ht = event.get("home_team", "")
            at = event.get("away_team", "")
            if not (name_match(ht, home_l) or name_match(at, home_l)):
                continue

            bookmakers = event.get("bookmakers", [])
            if not bookmakers:
                continue

            home_p, draw_p, away_p = [], [], []
            over25_p, under25_p = [], []
            names = []

            for bk in bookmakers[:8]:
                names.append(bk.get("title", ""))
                for mkt in bk.get("markets", []):
                    key = mkt.get("key")
                    if key == "h2h":
                        for oc in mkt.get("outcomes", []):
                            nm = oc.get("name", "").lower()
                            pr = float(oc.get("price", 0))
                            if name_match(nm, home_l):
                                home_p.append(pr)
                            elif "draw" in nm:
                                draw_p.append(pr)
                            else:
                                away_p.append(pr)
                    elif key == "totals":
                        for oc in mkt.get("outcomes", []):
                            pt = float(oc.get("point", 0))
                            if abs(pt - 2.5) < 0.1:
                                if oc.get("name", "").lower() == "over":
                                    over25_p.append(float(oc.get("price", 0)))
                                else:
                                    under25_p.append(float(oc.get("price", 0)))

            if home_p and away_p:
                ah = round(sum(home_p) / len(home_p), 2)
                ad = round(sum(draw_p) / len(draw_p), 2) if draw_p else 0
                aa = round(sum(away_p) / len(away_p), 2)
                total = (1/ah) + (1/ad if ad else 0) + (1/aa)
                result = {
                    "home_odds": ah,
                    "draw_odds": ad,
                    "away_odds": aa,
                    "bookmakers": ", ".join(names[:4]),
                    "implied_home_pct": round((1/ah)/total*100, 1),
                    "implied_draw_pct": round((1/ad)/total*100, 1) if ad else 0,
                    "implied_away_pct": round((1/aa)/total*100, 1),
                }
                if over25_p:
                    result["over25"] = round(sum(over25_p)/len(over25_p), 2)
                if under25_p:
                    result["under25"] = round(sum(under25_p)/len(under25_p), 2)
                return result
    except Exception:
        pass
    return {}


# ══════════════════════════════════════════════════════════════
# ELO REITING — meeskonna tugevuse hindamine tabeli põhjal
# ══════════════════════════════════════════════════════════════

def calc_elo_from_standings(standings, team_name):
    """
    Lihtne Elo-laadne tugevuse skoor tabeli statistika põhjal.
    Kasutab: võidud, kaotused, väravad, punkte.
    """
    if not standings:
        return 1500  # vaikeväärtus

    team_l = team_name.lower()
    for t in standings:
        if team_l in t.get("team", "").lower():
            try:
                played = max(int(t.get("played", 1) or 1), 1)
                pts = float(t.get("points", 0) or 0)
                gd = float(str(t.get("gd", 0) or 0).replace("+", ""))
                scored = float(t.get("scored", 0) or 0)
                # Normaliseeritud skoor mängude kohta
                pts_per_game = pts / played
                gd_per_game = gd / played
                goals_per_game = scored / played
                elo = 1500 + (pts_per_game * 100) + (gd_per_game * 30) + (goals_per_game * 20)
                return round(elo, 0)
            except Exception:
                return 1500
    return 1500


# ══════════════════════════════════════════════════════════════
# TÄISANALÜÜS — kogu andmete kogumine
# ══════════════════════════════════════════════════════════════

def full_match_analysis(home: str, away: str, league_code: str = "fifa.world"):
    """Kogub kõik andmed: vorm, H2H, vigastused, odds, Poisson, AI."""
    result = {
        "home": home, "away": away, "league_code": league_code,
        "odds": {}, "home_form": {}, "away_form": {},
        "h2h": {}, "home_injuries": [], "away_injuries": [],
        "home_news": [], "away_news": [],
        "home_roster": "N/A", "away_roster": "N/A",
        "poisson": {}, "home_elo": 1500, "away_elo": 1500,
        "prediction": "",
    }

    # Leia ESPN ID-d
    home_id, home_disp, home_lc = find_espn_team(home, league_code)
    away_id, away_disp, away_lc = find_espn_team(away, league_code)

    # Standings Elo jaoks
    standings = get_standings(league_code)
    result["home_elo"] = calc_elo_from_standings(standings, home)
    result["away_elo"] = calc_elo_from_standings(standings, away)

    # Vorm
    if home_id:
        result["home_form"] = get_team_form(home_id, home_lc)
    if away_id:
        result["away_form"] = get_team_form(away_id, away_lc)

    # H2H
    if home_id and away_id:
        result["h2h"] = get_h2h(home_id, away_id, home_lc)

    # Vigastused
    if home_id:
        result["home_injuries"] = get_injuries(home_id, home_lc)
    if away_id:
        result["away_injuries"] = get_injuries(away_id, away_lc)

    # Uudised
    result["home_news"] = get_team_news(home, league_code)
    result["away_news"] = get_team_news(away, league_code)

    # Koosseis
    if home_id:
        result["home_roster"] = get_team_roster(home_id, home_lc, home)
    if away_id:
        result["away_roster"] = get_team_roster(away_id, away_lc, away)

    # Odds
    result["odds"] = get_odds(home, away, league_code)

    # Poissoni mudel
    hf = result["home_form"]
    af = result["away_form"]
    league_avg = LEAGUE_AVG_GOALS.get(league_code, 2.6)

    home_scored = hf.get("avg_scored", 1.3)
    home_conceded = hf.get("avg_conceded", 1.0)
    away_scored = af.get("avg_scored", 1.1)
    away_conceded = af.get("avg_conceded", 1.2)

    # Kui vorm puudub, kasuta standings-põhist hinnangut
    if not hf and standings:
        for t in standings:
            if home.lower() in t.get("team","").lower():
                played = max(int(t.get("played",1) or 1),1)
                try:
                    home_scored = float(t.get("scored",1.3) or 1.3) / played
                    home_conceded = float(t.get("conceded",1.0) or 1.0) / played
                except Exception:
                    pass
    if not af and standings:
        for t in standings:
            if away.lower() in t.get("team","").lower():
                played = max(int(t.get("played",1) or 1),1)
                try:
                    away_scored = float(t.get("scored",1.1) or 1.1) / played
                    away_conceded = float(t.get("conceded",1.2) or 1.2) / played
                except Exception:
                    pass

    result["poisson"] = poisson_match(home_scored, home_conceded,
                                      away_scored, away_conceded,
                                      league_avg)

    # Groq AI analüüs
    result["prediction"] = _groq_predict(result)
    return result


def _groq_predict(r: dict) -> str:
    """Saadab kõik andmed Groq AI-le ennustuseks."""
    home, away = r["home"], r["away"]
    hf = r.get("home_form", {})
    af = r.get("away_form", {})
    h2h = r.get("h2h", {})
    odds = r.get("odds", {})
    pois = r.get("poisson", {})
    hi = r.get("home_injuries", [])
    ai_ = r.get("away_injuries", [])

    def form_txt(team, f):
        if not f:
            return f"{team}: andmed puuduvad"
        results_txt = "\n".join(f["results"][-5:]) if f.get("results") else ""
        return (f"{team} — vorm: {f.get('form','?')} | "
                f"keskmiselt {f.get('avg_scored','?')} väravat/mäng, "
                f"{f.get('avg_conceded','?')} vastu\n{results_txt}")

    def h2h_txt():
        if not h2h or not h2h.get("total"):
            return "H2H: andmed puuduvad"
        res = "\n".join(h2h.get("results", []))
        return (f"H2H (viimased {h2h['total']} mängu): "
                f"{home} {h2h['home_wins']}V — {h2h['draws']}V — {h2h['away_wins']}K\n{res}")

    odds_txt = (
        f"Koefitsiendid: {home} {odds.get('home_odds','?')} ({odds.get('implied_home_pct','?')}%) | "
        f"Viik {odds.get('draw_odds','?')} ({odds.get('implied_draw_pct','?')}%) | "
        f"{away} {odds.get('away_odds','?')} ({odds.get('implied_away_pct','?')}%)"
        + (f" | Üle 2.5: {odds.get('over25','?')}" if odds.get('over25') else "")
    ) if odds else "Koefitsiendid: pole saadaval"

    pois_txt = ""
    if pois:
        top = ", ".join([f"{h}:{a} ({p}%)" for h, a, p in pois.get("top_scores", [])])
        pois_txt = (f"Poissoni mudel: {home} võit {pois.get('home_win_pct')}% | "
                    f"Viik {pois.get('draw_pct')}% | {away} võit {pois.get('away_win_pct')}%\n"
                    f"Tõenäolisemad skoorid: {top}")

    inj_txt = ""
    if hi:
        inj_txt += f"{home} vigastused: {', '.join(hi[:3])}\n"
    if ai_:
        inj_txt += f"{away} vigastused: {', '.join(ai_[:3])}\n"

    elo_txt = f"Elo tugevus: {home} {r.get('home_elo',1500)} | {away} {r.get('away_elo',1500)}"

    news_home = "\n".join([f"• {n['title']}" for n in r.get("home_news",[])[:2]]) or "pole"
    news_away = "\n".join([f"• {n['title']}" for n in r.get("away_news",[])[:2]]) or "pole"

    context = f"""MÄNG: {home} vs {away}

{form_txt(home, hf)}

{form_txt(away, af)}

{h2h_txt()}

{elo_txt}

{odds_txt}

{pois_txt}

{inj_txt}
{home} ründajad: {r.get('home_roster','N/A')}
{away} ründajad: {r.get('away_roster','N/A')}

{home} uudised:\n{news_home}
{away} uudised:\n{news_away}"""

    try:
        resp = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": (
                    "Sa oled maailma parim jalgpallianalüütik ja statistik. "
                    "Kasuta KÕIKI antud andmeid: vormi, H2H-d, Elo reitingut, Poissoni mudelit, koefitsiente, vigastusi. "
                    "Vasta EESTI KEELES. Ole täpne, konkreetne ja struktureeritud."
                )},
                {"role": "user", "content": f"""{context}

Anna täielik ennustus EESTI KEELES järgmises formaadis:

🔍 VORMIANALÜÜS
[mõlema meeskonna hetkvorm, viimased tulemused, trend]

📊 H2H AJALUGU
[omavahelised tulemused, kes domineerib]

⚡ MEESKONNA TUGEVUS
[Elo reitingud, mida see tähendab]

⚖️ KOEFITSIENTIDE ANALÜÜS
[bookmaker'ite ootused, kas on väärtust]

🎯 POISSONI MUDELI ENNUSTUS
[matemaatiline tõenäosus, tõenäolisemad skoorid]

🏥 VIGASTUSED JA KOOSSEIS
[olulised puudujad, mõju mängule]

🎯 LÕPLIK ENNUSTUS
Tulemus: [KODU VÕIT / VIIK / KÜLAS VÕIT]
Ennustatav skoor: X:X
Kindlustase: [KÕRGE / KESKMINE / MADAL]

📈 TÕENÄOSUSED
Kodu: X% | Viik: X% | Külas: X%

💡 PEAMISED PÕHJUSED
[3 kõige olulisemat faktorit]

⚠️ RISKID
[mis võiks ennustuse ümber lükata]"""}
            ],
            max_tokens=1400,
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"❌ AI viga: {e}"


# ══════════════════════════════════════════════════════════════
# ÜLDINE AI KÜSIMUS
# ══════════════════════════════════════════════════════════════

def answer_football_question(question: str) -> str:
    try:
        resp = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": "Sa oled maailma parim jalgpallianalüütik. Vasta EESTI KEELES. Ole täpne ja põhjalik."},
                {"role": "user", "content": question}
            ],
            max_tokens=1000,
        )
        return resp.choices[0].message.content
    except Exception as e:
        return f"❌ Viga: {e}"


# ══════════════════════════════════════════════════════════════
# VORMISTUS
# ══════════════════════════════════════════════════════════════

def confidence_bar(pct):
    try:
        filled = int(float(pct) / 10)
        return "█" * filled + "░" * (10 - filled) + f" {pct}%"
    except Exception:
        return f"{pct}%"


def form_emoji(form_str: str) -> str:
    icons = {"V": "🟢", "I": "🟡", "K": "🔴"}
    return " ".join(icons.get(c, "⚪") for c in form_str[-5:])


def format_match_report(r: dict, match_num: int = 0, total: int = 0) -> str:
    home, away = r["home"], r["away"]
    odds = r.get("odds", {})
    hf = r.get("home_form", {})
    af = r.get("away_form", {})
    h2h = r.get("h2h", {})
    pois = r.get("poisson", {})
    pred = r.get("prediction", "")
    hi = r.get("home_injuries", [])
    ai_ = r.get("away_injuries", [])

    header = f"⚽ MÄNG {match_num}/{total}" if match_num else "🔮 MÄNGU ENNUSTUS"
    msg = (
        f"╔══════════════════════════════════╗\n"
        f"║  {header:<32}║\n"
        f"╚══════════════════════════════════╝\n\n"
        f"🏠 <b>{home}</b>\n        🆚\n✈️ <b>{away}</b>\n\n"
    )

    # Vorm
    if hf or af:
        msg += "━━━ 📈 VIIMANE VORM ━━━\n"
        if hf:
            msg += f"🏠 {home}: <b>{hf.get('form','?')}</b> {form_emoji(hf.get('form',''))}\n"
            msg += f"   ⚽ {hf.get('avg_scored','?')} väravat/m | 🥅 {hf.get('avg_conceded','?')} vastu/m\n"
        if af:
            msg += f"✈️ {away}: <b>{af.get('form','?')}</b> {form_emoji(af.get('form',''))}\n"
            msg += f"   ⚽ {af.get('avg_scored','?')} väravat/m | 🥅 {af.get('avg_conceded','?')} vastu/m\n"
        msg += "\n"

    # H2H
    if h2h and h2h.get("total", 0) > 0:
        msg += (
            f"━━━ ⚔️ OMAVAHELINE H2H ━━━\n"
            f"📊 {home} {h2h['home_wins']}V — {h2h['draws']}Vi — {h2h['away_wins']}K (viimased {h2h['total']})\n"
        )
        for res in h2h.get("results", [])[-3:]:
            msg += f"   {res}\n"
        msg += "\n"

    # Elo
    he, ae = r.get("home_elo", 1500), r.get("away_elo", 1500)
    if he != 1500 or ae != 1500:
        diff = he - ae
        advantage = f"→ {home} +{diff:.0f}" if diff > 50 else (f"→ {away} +{-diff:.0f}" if diff < -50 else "→ Tasavägine")
        msg += f"━━━ ⚡ ELO TUGEVUS ━━━\n🏠 {home}: <b>{he:.0f}</b> | ✈️ {away}: <b>{ae:.0f}</b>  {advantage}\n\n"

    # Poisson
    if pois:
        msg += (
            f"━━━ 🧮 POISSONI MUDEL ━━━\n"
            f"🏠 {home} võit: <b>{pois.get('home_win_pct')}%</b> | "
            f"🤝 Viik: <b>{pois.get('draw_pct')}%</b> | "
            f"✈️ {away} võit: <b>{pois.get('away_win_pct')}%</b>\n"
            f"📐 Oodatavad väravad: <b>{pois.get('lam_home')}</b> – <b>{pois.get('lam_away')}</b>\n"
        )
        top = pois.get("top_scores", [])
        if top:
            scores_txt = "  |  ".join([f"{h}:{a} ({p}%)" for h, a, p in top[:3]])
            msg += f"🎯 Tõenäolisemad skoorid: <b>{scores_txt}</b>\n"
        msg += "\n"

    # Odds
    if odds:
        hp = odds.get("implied_home_pct", 0)
        dp = odds.get("implied_draw_pct", 0)
        ap = odds.get("implied_away_pct", 0)
        msg += (
            f"━━━ 📊 BOOKMAKER ODDS ━━━\n"
            f"🏠 <b>{home}:</b>  {odds.get('home_odds','?')}  {confidence_bar(hp)}\n"
            f"🤝 Viik:         {odds.get('draw_odds','?')}  {confidence_bar(dp)}\n"
            f"✈️ <b>{away}:</b> {odds.get('away_odds','?')}  {confidence_bar(ap)}\n"
        )
        if odds.get("over25"):
            msg += f"⚽ Üle 2.5 väravat: <b>{odds.get('over25')}</b> | Alla 2.5: <b>{odds.get('under25','?')}</b>\n"
        if odds.get("bookmakers"):
            msg += f"📌 <i>{odds['bookmakers']}</i>\n"
        msg += "\n"

    # Vigastused
    if hi or ai_:
        msg += "━━━ 🏥 VIGASTUSED ━━━\n"
        if hi:
            msg += f"🏠 {home}: " + ", ".join(hi[:3]) + "\n"
        if ai_:
            msg += f"✈️ {away}: " + ", ".join(ai_[:3]) + "\n"
        msg += "\n"

    # AI ennustus
    msg += f"━━━ 🤖 AI TÄISANALÜÜS ━━━\n{pred}\n\n━━━━━━━━━━━━━━━━━━━━━━━━\n<i>⚠️ Mängi vastutustundlikult.</i>"
    return msg


def format_standings(standings, league_name):
    if not standings:
        return "❌ Seisu ei leitud."
    msg = f"╔══════════════════════════════════╗\n║  🏆 PUNKTISEIS                    ║\n╚══════════════════════════════════╝\n{league_name}\n\n"
    current_group = None
    for i, t in enumerate(standings[:32], 1):
        if t.get("group") and t["group"] != current_group:
            current_group = t["group"]
            msg += f"\n<b>📌 {current_group}</b>\n"
            msg += "<code> #  Meeskond           M  V  Vi K  GD  Pts</code>\n"
        gd = str(t['gd'])
        try:
            if float(str(t['gd']).replace("+","")) > 0:
                gd = f"+{t['gd']}"
        except Exception:
            pass
        msg += f"<code>{str(i)+'.':<3} {t['team'][:18]:<18} {str(t['played']):>2} {str(t['wins']):>2} {str(t['draws']):>2} {str(t['losses']):>2} {gd:>4} {str(t['points']):>4}</code>\n"
    msg += "\n<i>M=Mängud V=Võidud Vi=Viigid K=Kaotused GD=Väravad Pts=Punktid</i>"
    return msg


def find_league(text: str) -> str:
    text_up = text.upper()
    for key, code in LEAGUES.items():
        if key in text_up:
            return code
    return "fifa.world"


# ══════════════════════════════════════════════════════════════
# TELEGRAM KÄSUD
# ══════════════════════════════════════════════════════════════

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚽ <b>JALGPALLI ENNUSTUS BOT V2 — PRO</b>\n\n"
        "📡 <b>Andmeallikad:</b>\n"
        "  • ESPN (tasuta) — vorm, H2H, vigastused, koosseis, uudised\n"
        "  • The Odds API — reaalajas koefitsiendid\n"
        "  • Poissoni mudel — matemaatiline skooriennustus\n"
        "  • Elo reiting — meeskonna tugevus\n"
        "  • Groq AI — täielik analüüs\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🌍 <b>/mm</b> — MM 2026 tänased mängud täisanalüüsiga\n"
        "🔮 <b>/ennusta</b> England vs Croatia — täisanalüüs\n"
        "📅 <b>/mangud</b> [liiga] — järgmised mängud\n"
        "🏆 <b>/seis</b> [liiga] — punktitabel\n"
        "🎯 <b>/turniir</b> [liiga] — turniiri ennustus\n"
        "📋 <b>/liigad</b> — kõik toetatud liigad\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Kirjuta ka lihtsalt: <i>England vs Croatia</i>\n"
        "⚠️ <i>Mängi vastutustundlikult.</i>",
        parse_mode=ParseMode.HTML
    )


async def cmd_mm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    today = datetime.now().strftime("%d.%m.%Y")
    weekday = ["Esmaspäev","Teisipäev","Kolmapäev","Neljapäev","Reede","Laupäev","Pühapäev"][datetime.now().weekday()]

    await update.message.reply_text(
        f"🌍 <b>FIFA MM 2026 — PÄEVA ENNUSTUSED</b>\n"
        f"📅 {weekday}, {today}\n\n"
        f"⏳ Skanin: vorm · H2H · Poisson · Elo · Odds · AI...\n<i>Võtab ~2 minutit.</i>",
        parse_mode=ParseMode.HTML
    )

    matches = get_today_matches("fifa.world")
    fallback = False
    if not matches:
        matches = get_upcoming_matches("fifa.world", limit=5)
        fallback = True

    if not matches:
        overview = answer_football_question(
            "Anna täielik ülevaade FIFA MM 2026 hetkeseisust eesti keeles: "
            "kes on edasi pääsenud, kes välja langenud, favoriidid, parimad mängijad."
        )
        standings = get_standings("fifa.world")
        await update.message.reply_text(
            f"╔══════════════════════════════════╗\n║  🌍 FIFA MM 2026 — ÜLEVAADE      ║\n╚══════════════════════════════════╝\n\n{overview}",
            parse_mode=ParseMode.HTML
        )
        if standings:
            for chunk in [format_standings(standings, "🌍 FIFA MM 2026")[i:i+4000] for i in range(0, len(format_standings(standings, "🌍 FIFA MM 2026")), 4000)]:
                await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)
        return

    note = "📌 <i>Täna pole mänge — ennustan järgmisi mänge.</i>\n\n" if fallback else ""
    await update.message.reply_text(
        f"{note}✅ Leitud <b>{len(matches)} mängu</b>. Analüüsin...",
        parse_mode=ParseMode.HTML
    )

    for i, m in enumerate(matches, 1):
        home, away = m["home"], m["away"]
        await update.message.reply_text(
            f"🔄 <b>Mäng {i}/{len(matches)}: {home} vs {away}</b>\nLaen andmeid...",
            parse_mode=ParseMode.HTML
        )
        r = full_match_analysis(home, away, "fifa.world")
        msg = format_match_report(r, i, len(matches))
        for chunk in [msg[j:j+4000] for j in range(0, len(msg), 4000)]:
            await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)

    standings = get_standings("fifa.world")
    if standings:
        seis = format_standings(standings, "🌍 FIFA MM 2026")
        for chunk in [seis[i:i+4000] for i in range(0, len(seis), 4000)]:
            await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)

    match_list = ", ".join([f"{m['home']} vs {m['away']}" for m in matches])
    summary = answer_football_question(
        f"Tänased MM 2026 mängud: {match_list}. "
        f"Anna lühike kokkuvõte: milline on täna kindlaim ennustus? Max 3 lauset eesti keeles."
    )
    await update.message.reply_text(
        f"╔══════════════════════════════════╗\n║  💡 PÄEVA KOKKUVÕTE              ║\n╚══════════════════════════════════╝\n\n{summary}\n\n<i>Kasuta /mm iga päev!</i>",
        parse_mode=ParseMode.HTML
    )


async def cmd_ennusta(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args) if context.args else ""
    if " vs " in text.lower():
        parts = text.lower().split(" vs ")
        home = parts[0].strip().title()
        away = parts[1].strip().title()
    elif len(context.args) >= 2:
        home = context.args[0].title()
        away = context.args[-1].title()
    else:
        await update.message.reply_text(
            "❌ Kasuta: <b>/ennusta England vs Croatia</b>\n"
            "Liiga lisamiseks: <b>/ennusta Arsenal vs Chelsea PL</b>",
            parse_mode=ParseMode.HTML
        )
        return

    league_code = find_league(text)
    league_name = LEAGUE_NAMES.get(league_code, "")
    await update.message.reply_text(
        f"🔄 <b>Analüüsin: {home} vs {away}</b>\n"
        f"📡 Laen: vorm · H2H · vigastused · Poisson · Elo · Odds · AI...",
        parse_mode=ParseMode.HTML
    )
    r = full_match_analysis(home, away, league_code)
    msg = format_match_report(r)
    for chunk in [msg[i:i+4000] for i in range(0, len(msg), 4000)]:
        await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)


async def cmd_mangud(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args).upper() if context.args else "MM"
    league_code = find_league(text)
    league_name = LEAGUE_NAMES.get(league_code, league_code)
    await update.message.reply_text(f"📅 Laen {league_name} mänge...", parse_mode=ParseMode.HTML)
    matches = get_upcoming_matches(league_code)
    if not matches:
        await update.message.reply_text("❌ Mänge ei leitud. Proovi: /liigad", parse_mode=ParseMode.HTML)
        return
    msg = f"╔══════════════════════════════════╗\n║  📅 JÄRGMISED MÄNGUD              ║\n╚══════════════════════════════════╝\n{league_name}\n\n"
    for m in matches:
        status = (f"🔴 <b>LIVE</b> {m['score_home']}:{m['score_away']}" if m["in_progress"]
                  else (f"✅ {m['score_home']}:{m['score_away']}" if m["completed"]
                        else f"🕐 <b>{m['date']}</b>"))
        msg += f"🏠 <b>{m['home']}</b> vs <b>{m['away']}</b> ✈️\n   {status}"
        if m.get("venue"):
            msg += f" · {m['venue']}"
        msg += "\n\n"
    msg += "━━━━━━━━━━━━━━━━━━━━━━━━\n💡 <i>/ennusta [tiim1] vs [tiim2]</i>"
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML)


async def cmd_seis(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args).upper() if context.args else "MM"
    league_code = find_league(text)
    league_name = LEAGUE_NAMES.get(league_code, league_code)
    await update.message.reply_text(f"🏆 Laen {league_name} seisu...", parse_mode=ParseMode.HTML)
    standings = get_standings(league_code)
    msg = format_standings(standings, league_name)
    for chunk in [msg[i:i+4000] for i in range(0, len(msg), 4000)]:
        await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)


async def cmd_turniir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args).upper() if context.args else "MM"
    league_code = find_league(text)
    league_name = LEAGUE_NAMES.get(league_code, league_code)
    await update.message.reply_text(f"🎯 Analüüsin {league_name}...", parse_mode=ParseMode.HTML)
    standings = get_standings(league_code)
    seis_txt = "\n".join([f"{i}. {t['team']} — {t['points']} p" for i, t in enumerate(standings[:16], 1)]) if standings else ""
    question = (f"Ennusta {league_name}. {'Seis: ' + seis_txt if seis_txt else 'Turniir pole alanud.'} "
                f"Kes võidab? TOP 3 kandidaati? Üllatus? Pettumus? Parim mängija? Max 300 sõna eesti keeles.")
    pred = answer_football_question(question)
    msg = (f"╔══════════════════════════════════╗\n║  🎯 TURNIIRI ENNUSTUS             ║\n╚══════════════════════════════════╝\n"
           f"{league_name}\n\n{pred}\n\n━━━━━━━━━━━━━━━━━━━━━━━━\n<i>⚠️ AI ennustus. Jalgpall on ettearvamatu!</i>")
    for chunk in [msg[i:i+4000] for i in range(0, len(msg), 4000)]:
        await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)


async def cmd_liigad(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "╔══════════════════════════════════╗\n║  📋 TOETATUD LIIGAD              ║\n╚══════════════════════════════════╝\n\n"
        "<b>Rahvusvahelised:</b>\n"
        "  <code>MM</code> — FIFA MM 2026 🌍\n"
        "  <code>EM</code> / <code>EURO</code> — Euroopa Meistrivõistlused 🇪🇺\n"
        "  <code>NL</code> / <code>NATIONS</code> — Rahvuste Liiga 🏆\n"
        "  <code>CL</code> — Meistrite Liiga ⭐\n"
        "  <code>EL</code> — Euroopa Liiga 🟠\n\n"
        "<b>Riikide liigad:</b>\n"
        "  <code>PL</code> — Premier League 🏴󠁧󠁢󠁥󠁮󠁧󠁿\n"
        "  <code>BUNDES</code> — Bundesliga 🇩🇪\n"
        "  <code>LALIGA</code> — La Liga 🇪🇸\n"
        "  <code>SERIEA</code> — Serie A 🇮🇹\n"
        "  <code>LIGUE1</code> — Ligue 1 🇫🇷\n\n"
        "<b>Näited:</b>\n"
        "  /ennusta England vs France MM\n"
        "  /ennusta Arsenal vs Chelsea PL\n"
        "  /seis PL · /turniir CL · /mangud CL",
        parse_mode=ParseMode.HTML
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if " vs " in text.lower():
        parts = text.lower().split(" vs ")
        home = parts[0].strip().title()
        away = parts[1].strip().split()[0].title() if parts[1].strip() else parts[1].strip().title()
        league_code = find_league(text)
        await update.message.reply_text(
            f"🔄 <b>Analüüsin: {home} vs {away}</b>\n📡 Laen andmeid...",
            parse_mode=ParseMode.HTML
        )
        r = full_match_analysis(home, away, league_code)
        msg = format_match_report(r)
        for chunk in [msg[i:i+4000] for i in range(0, len(msg), 4000)]:
            await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)
        return

    await update.message.reply_text("⚽ <b>Otsin vastust...</b>", parse_mode=ParseMode.HTML)
    answer = answer_football_question(text)
    msg = (f"╔══════════════════════════════════╗\n║  🤖 AI ANALÜÜS                   ║\n╚══════════════════════════════════╝\n\n"
           f"{answer}\n\n━━━━━━━━━━━━━━━━━━━━━━━━\n<i>Käsud: /mm · /ennusta · /mangud · /seis · /turniir</i>")
    for chunk in [msg[i:i+4000] for i in range(0, len(msg), 4000)]:
        await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)


# ══════════════════════════════════════════════════════════════
# KÄIVITAMINE
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("⚽ Jalgpalli ennustus bot V2 PRO käivitub...")
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start",   start))
    app.add_handler(CommandHandler("mm",      cmd_mm))
    app.add_handler(CommandHandler("ennusta", cmd_ennusta))
    app.add_handler(CommandHandler("mangud",  cmd_mangud))
    app.add_handler(CommandHandler("seis",    cmd_seis))
    app.add_handler(CommandHandler("turniir", cmd_turniir))
    app.add_handler(CommandHandler("liigad",  cmd_liigad))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    print("✅ Bot töötab! /mm /ennusta /mangud /seis /turniir /liigad")
    app.run_polling()
