import random
import math
from firebase_functions import firestore_fn
from firebase_admin import initialize_app, firestore, get_app

try:
    get_app()
except ValueError:
    initialize_app()

def compute_score(entry: dict) -> float:
    # Point values from BIOBUZZ Competition Manual, Table 10-2
    score = 0.0
    if entry.get("leaveAuto"): score += 3            # LEAVE
    if entry.get("parkAuto"): score += 5             # AUTO PARK
    score += entry.get("tipsAuto", 0) * 20           # AUTO HIVE TIP
    score += entry.get("tipsTeleop", 0) * 20         # TELEOP HIVE TIP
    score += entry.get("cellBallsEndgame", 0) * 2    # POLLEN/NECTAR remaining in CELL
    score += entry.get("pollenFlowers", 0) * 2       # POLLEN in owned FLOWER
    score += entry.get("nectarFlowers", 0) * 2       # NECTAR in owned FLOWER
    if entry.get("endgamePark"): score += 5          # TELEOP PARK
    return score

@firestore_fn.on_document_created(document="rawEntries/{docId}")
def run_simulation(event: firestore_fn.Event[firestore_fn.DocumentSnapshot]) -> None:
    db = firestore.client()
    data = event.data.to_dict()
    team_number = data.get("teamNumber")
    if not team_number: return
    team_number = str(team_number)

    entries_ref = db.collection("rawEntries")
    docs = list(entries_ref.where("teamNumber", "==", int(team_number)).stream())
    if not docs:
        docs = list(entries_ref.where("teamNumber", "==", team_number).stream())
    if not docs: return

    entries_data = [d.to_dict() for d in docs]

    # 0. SUPPRESSED ENTRIES — skip any form flagged excluded: true
    entries_data = [e for e in entries_data if not e.get("excluded")]
    if not entries_data: return

    # Sort by match number (timestamp is stored as text, so it sorts wrong)
    entries_data.sort(key=lambda x: x.get("matchNumber", 0))

    # 1. DUPLICATE DETECTION — skip entries with same match number
    seen_matches = set()
    filtered_entries = []
    for entry in entries_data:
        match_num = entry.get("matchNumber")
        if match_num and match_num in seen_matches:
            continue
        if match_num:
            seen_matches.add(match_num)
        filtered_entries.append(entry)

    match_scores = [compute_score(e) for e in filtered_entries]
    n = len(match_scores)
    if n == 0: return

    # 2. OUTLIER REMOVAL — remove scores beyond 2 std devs (only if 4+ matches)
    if n >= 4:
        avg_raw = sum(match_scores) / n
        std_raw = math.sqrt(sum((s - avg_raw) ** 2 for s in match_scores) / (n - 1))
        match_scores = [s for s in match_scores if abs(s - avg_raw) <= 2 * std_raw]
        n = len(match_scores)

    # 3. WEIGHTED RECENCY — later matches count more
    weights = [1 + 0.1 * i for i in range(n)]
    total_weight = sum(weights)
    avg = sum(w * s for w, s in zip(weights, match_scores)) / total_weight
    variance = sum(w * (s - avg) ** 2 for w, s in zip(weights, match_scores)) / total_weight
    std_dev = math.sqrt(variance) if variance > 0 else 10.0

    # 4. TREND DETECTION — is the team improving or declining?
    trend = "stable"
    if n >= 3:
        first_half = match_scores[:n // 2]
        second_half = match_scores[n // 2:]
        first_avg = sum(first_half) / len(first_half)
        second_avg = sum(second_half) / len(second_half)
        diff = second_avg - first_avg
        if diff > 10:
            trend = "improving"
        elif diff < -10:
            trend = "declining"

    NUM_SIMULATIONS = 10_000
    wins = 0
    sim_scores = []
    for _ in range(NUM_SIMULATIONS):
        sim_score = max(0.0, random.gauss(avg, std_dev))
        opp_score = max(0.0, random.gauss(60, 25))
        sim_scores.append(sim_score)
        if sim_score > opp_score: wins += 1

    sim_scores.sort()

    result = {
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

    db.collection("simulationResults").document(team_number).set(result)
    