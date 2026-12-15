import math
import random
import firebase_admin
from firebase_admin import credentials, firestore

cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)
db = firestore.client()

NUM_SIMULATIONS = 10_000


def compute_score(entry: dict) -> float:
    # Point values from BIOBUZZ Competition Manual, Table 10-2
    score = 0.0
    if entry.get("leaveAuto"): score += 3
    if entry.get("parkAuto"): score += 5
    score += entry.get("tipsAuto", 0) * 20
    score += entry.get("tipsTeleop", 0) * 20
    score += entry.get("cellBallsEndgame", 0) * 2
    score += entry.get("pollenFlowers", 0) * 2
    score += entry.get("nectarFlowers", 0) * 2
    if entry.get("endgamePark"): score += 5
    return score


def build_result(team_number: str, entries: list):
    # 0. Skip suppressed entries
    entries = [e for e in entries if not e.get("excluded")]
    if not entries:
        return None

    entries.sort(key=lambda x: x.get("matchNumber", 0))

    # 1. Duplicate detection
    seen = set()
    filtered = []
    for e in entries:
        m = e.get("matchNumber")
        if m and m in seen:
            continue
        if m:
            seen.add(m)
        filtered.append(e)

    match_scores = [compute_score(e) for e in filtered]
    n = len(match_scores)
    if n == 0:
        return None

    # 2. Outlier removal (4+ matches)
    if n >= 4:
        avg_raw = sum(match_scores) / n
        std_raw = math.sqrt(sum((s - avg_raw) ** 2 for s in match_scores) / (n - 1))
        match_scores = [s for s in match_scores if abs(s - avg_raw) <= 2 * std_raw]
        n = len(match_scores)

    # 3. Weighted recency
    weights = [1 + 0.1 * i for i in range(n)]
    total_weight = sum(weights)
    avg = sum(w * s for w, s in zip(weights, match_scores)) / total_weight
    variance = sum(w * (s - avg) ** 2 for w, s in zip(weights, match_scores)) / total_weight
    std_dev = math.sqrt(variance) if variance > 0 else 10.0

    # 4. Trend detection
    trend = "stable"
    if n >= 3:
        first_half = match_scores[: n // 2]
        second_half = match_scores[n // 2:]
        diff = sum(second_half) / len(second_half) - sum(first_half) / len(first_half)
        if diff > 10:
            trend = "improving"
        elif diff < -10:
            trend = "declining"

    wins = 0
    sim_scores = []
    for _ in range(NUM_SIMULATIONS):
        s = max(0.0, random.gauss(avg, std_dev))
        o = max(0.0, random.gauss(60, 25))
        sim_scores.append(s)
        if s > o:
            wins += 1
    sim_scores.sort()

    return {
        "teamNumber": team_number,
        "matchesAnalyzed": n,
        "observedAvg": round(avg, 2),
        "observedStdDev": round(std_dev, 2),
        "observedMin": round(min(match_scores), 2),
        "observedMax": round(max(match_scores), 2),
        "winProbability": round(wins / NUM_SIMULATIONS, 4),
        "simAvg": round(sum(sim_scores) / NUM_SIMULATIONS, 2),
        "simMin": round(sim_scores[0], 2),
        "simMax": round(sim_scores[-1], 2),
        "p10": round(sim_scores[int(0.10 * NUM_SIMULATIONS)], 2),
        "p25": round(sim_scores[int(0.25 * NUM_SIMULATIONS)], 2),
        "p50": round(sim_scores[int(0.50 * NUM_SIMULATIONS)], 2),
        "p75": round(sim_scores[int(0.75 * NUM_SIMULATIONS)], 2),
        "p90": round(sim_scores[int(0.90 * NUM_SIMULATIONS)], 2),
        "numSimulations": NUM_SIMULATIONS,
        "trend": trend,
        "updatedAt": firestore.SERVER_TIMESTAMP,
    }


def main():
    by_team = {}
    for doc in db.collection("rawEntries").stream():
        d = doc.to_dict()
        team = d.get("teamNumber")
        if not team:
            continue
        by_team.setdefault(str(team), []).append(d)

    print(f"Found {len(by_team)} teams.")
    for team, entries in sorted(by_team.items()):
        result = build_result(team, entries)
        if result is None:
            print(f"  {team}: no usable entries, skipped")
            continue
        db.collection("simulationResults").document(team).set(result)
        print(f"  {team}: {result['matchesAnalyzed']} matches, "
              f"avg {result['observedAvg']}, win prob {result['winProbability']:.0%}")
    print("Done.")


if __name__ == "__main__":
    main()
