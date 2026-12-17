"""Synthetic health-system source data, delivered as monthly landing batches.

The simulation is mechanistic rather than random noise, so the analytics have real
structure to find:

* ED arrivals follow hour-of-day, day-of-week, seasonal and growth patterns.
* Waits to see a physician grow with ED crowding and inpatient occupancy, and
  long waits drive "left without being seen" (LWBS).
* Boarding (decision-to-admit to leaving the ED) depends on the *actual* inpatient
  census computed from simulated admissions: access block.
* Readmission risk depends on age, chronic conditions, diagnosis, length of stay,
  discharge disposition and facility.

Source extracts land as data/landing/<YYYY-MM>/*.parquet, the way a monthly feed
would: visits still in the department at month end arrive incomplete (version 1)
and are completed in the next batch (version 2), and some triage levels are
corrected after the fact.
"""
from __future__ import annotations

import json
import shutil

import duckdb
import numpy as np
import pandas as pd

from . import config as C

RNG_SEED = C.SEED


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def _facility_history() -> pd.DataFrame:
    """One row per facility attribute version (what the source system would report over time)."""
    rows = []
    bed, pit = C.EVENTS["bed_expansion"], C.EVENTS["physician_in_triage"]
    for f in C.FACILITIES:
        base = dict(facility_code=f.code, facility_name=f.name, zone=f.zone, city=f.city,
                    facility_type=f.kind, inpatient_beds=f.beds, ed_triage_model="Standard")
        rows.append(base | {"valid_from": C.START})
        if f.code == bed["facility"]:
            rows.append(base | {"inpatient_beds": bed["beds_after"], "valid_from": bed["date"]})
        if f.code == pit["facility"]:
            rows.append(base | {"ed_triage_model": "Physician-in-triage", "valid_from": pit["date"]})
    return pd.DataFrame(rows)


def _beds_by_day(days: pd.DatetimeIndex) -> np.ndarray:
    beds = np.array([[f.beds for f in C.FACILITIES]] * len(days), dtype=float)
    ev = C.EVENTS["bed_expansion"]
    fi = [f.code for f in C.FACILITIES].index(ev["facility"])
    beds[days >= ev["date"], fi] = ev["beds_after"]
    return beds


def _patients(rng, n_by_zone: dict) -> pd.DataFrame:
    frames = []
    for zone, n in n_by_zone.items():
        age_band = rng.choice(4, n, p=[0.18, 0.35, 0.24, 0.23])
        lo, hi = np.array([0, 18, 45, 65])[age_band], np.array([17, 44, 64, 98])[age_band]
        age_2025 = rng.integers(lo, hi + 1)
        chronic = rng.poisson(0.15 + np.clip(age_2025 - 30, 0, None) / 25)
        chronic = np.minimum(chronic, 6)
        frailty = rng.gamma(1.0, 1.0, n) * (1 + 0.35 * chronic)   # heavy tail -> frequent users
        frames.append(pd.DataFrame({
            "home_zone": zone, "birth_year": 2025 - age_2025, "sex": rng.choice(["F", "M"], n),
            "chronic_conditions": chronic, "_weight": frailty,
        }))
    pts = pd.concat(frames, ignore_index=True)
    tokens = rng.choice(16 ** 10, size=len(pts), replace=False)
    pts.insert(0, "patient_id", [f"P{t:010x}" for t in tokens])   # pseudonymous token, no real identifier
    return pts


def _sample_patients(rng, pts: pd.DataFrame, zone_of_event: np.ndarray, extra_weight=None) -> np.ndarray:
    """Pick a patient for each event from the event's zone, proportional to frailty."""
    out = np.empty(len(zone_of_event), dtype=np.int64)
    for zone in np.unique(zone_of_event):
        cand = np.flatnonzero(pts.home_zone.values == zone)
        w = pts._weight.values[cand] * (1 if extra_weight is None else extra_weight[cand])
        idx = np.flatnonzero(zone_of_event == zone)
        out[idx] = rng.choice(cand, size=len(idx), p=w / w.sum())
    return out


def _arrivals(rng, hours: pd.DatetimeIndex):
    """Poisson arrivals per facility-hour; returns arrays plus a crowding index per arrival."""
    hour_prof = np.array([0.45, 0.38, 0.33, 0.30, 0.30, 0.35, 0.50, 0.75, 1.05, 1.30, 1.42, 1.48,
                          1.47, 1.43, 1.40, 1.38, 1.36, 1.35, 1.33, 1.28, 1.18, 1.02, 0.82, 0.62])
    hour_prof = hour_prof / hour_prof.mean()
    dow_prof = np.array([1.10, 1.03, 1.00, 0.98, 0.97, 0.95, 0.97])
    doy = hours.day_of_year.values
    season = 1 + 0.07 * np.cos(2 * np.pi * (doy - 20) / 365.25)
    sv = C.EVENTS["respiratory_surge"]
    surge = np.where((hours >= sv["start"]) & (hours < pd.Timestamp(sv["end"]) + pd.Timedelta(days=1)),
                     sv["volume_factor"], 1.0)
    years = (hours - pd.Timestamp(C.START)).days.values / 365.25
    growth = 1.03 ** years
    shape = hour_prof[hours.hour.values] * dow_prof[hours.day_of_week.values] * season * surge * growth
    base = np.array([f.ed_visits_day / 24 for f in C.FACILITIES])
    lam = base[:, None] * shape[None, :]                          # facility x hour
    counts = rng.poisson(lam)
    # crowding: arrivals over the last 3 hours relative to what is normal for that facility and hour
    k = np.ones(3)
    roll_obs = np.array([np.convolve(c, k)[: c.size] for c in counts])
    roll_exp = np.array([np.convolve(m, k)[: m.size] for m in base[:, None] * (hour_prof[hours.hour.values] * dow_prof[hours.day_of_week.values])[None, :]])
    crowd = np.clip(roll_obs / np.maximum(roll_exp, 0.5), 0.4, 3.0)
    fi, hi = np.nonzero(counts)
    reps = counts[fi, hi]
    fi, hi = np.repeat(fi, reps), np.repeat(hi, reps)
    arrival = hours[hi] + pd.to_timedelta(rng.uniform(0, 3600, len(hi)), unit="s")
    return fi, arrival, crowd[fi, hi]


def _daily_census(fac_idx, start_ts, end_ts, days: pd.DatetimeIndex) -> np.ndarray:
    """Midnight census per facility-day from admission intervals (difference array)."""
    nd, nf = len(days), len(C.FACILITIES)
    d0 = pd.Timestamp(days[0])
    s = np.ceil((pd.DatetimeIndex(start_ts) - d0) / pd.Timedelta(days=1)).astype(int)
    e = np.ceil((pd.DatetimeIndex(end_ts) - d0) / pd.Timedelta(days=1)).astype(int)
    s, e = np.clip(s, 0, nd), np.clip(e, 0, nd)
    diff = np.zeros((nd + 1, nf))
    np.add.at(diff, (s, fac_idx), 1)
    np.add.at(diff, (e, fac_idx), -1)
    return np.cumsum(diff, axis=0)[:nd]


def _los_days(rng, dx: np.ndarray, age: np.ndarray) -> np.ndarray:
    med = np.array([C.DX_GROUPS[d][0] for d in dx])
    sig = np.array([C.DX_GROUPS[d][1] for d in dx])
    med = med * (1 + 0.008 * np.clip(age - 50, 0, None))
    return np.exp(np.log(med) + sig * rng.standard_normal(len(dx)))


def generate(out_dir=C.LANDING, seed: int = RNG_SEED) -> dict:
    rng = np.random.default_rng(seed)
    days = pd.date_range(C.START, C.END, freq="D")
    hours = pd.date_range(C.START, pd.Timestamp(C.END) + pd.Timedelta(hours=23), freq="h")
    fac = pd.DataFrame([f.__dict__ for f in C.FACILITIES])
    codes = fac.code.values
    nf = len(fac)

    # ------------------------------------------------------------ ED arrivals and patients
    fi, arrival, crowd = _arrivals(rng, hours)
    n = len(fi)
    zone_of_fac = fac.zone.values
    visits_by_zone = pd.Series(zone_of_fac[fi]).value_counts()
    pts = _patients(rng, {z: int(0.36 * visits_by_zone[z]) for z in C.ZONES})
    pidx = _sample_patients(rng, pts, zone_of_fac[fi])
    age = arrival.year.values - pts.birth_year.values[pidx]
    age = np.clip(age, 0, 105)
    chronic = pts.chronic_conditions.values[pidx]

    ambulance = rng.random(n) < (0.12 + 0.30 * (age >= 75) + 0.05 * (chronic >= 3))
    # Acuity score depends on arrival mode, age and chronic conditions; CTAS levels are cut at
    # score quantiles so the overall mix matches a typical Canadian ED (about 1/17/47/29/6 %).
    score = rng.standard_normal(n) + 0.75 * ambulance + 0.35 * (age >= 65) + 0.08 * chronic
    cuts = np.quantile(score, 1 - np.cumsum([0.012, 0.17, 0.47, 0.29]))
    ctas = 1 + (score < cuts[0]).astype(int) + (score < cuts[1]) + (score < cuts[2]) + (score < cuts[3])
    complaint = rng.choice(C.COMPLAINTS, n, p=[0.14, 0.09, 0.13, 0.22, 0.08, 0.07, 0.27])

    # Provisional dispositions (needed to build the inpatient census before boarding is known)
    p_admit = np.array([0, 0.60, 0.26, 0.08, 0.02, 0.005])[ctas] * (1 + 0.5 * (age >= 75)) * (1 + 0.08 * chronic)
    p_admit = np.clip(p_admit, 0, 0.95)
    u = rng.random(n)
    triage_ts = arrival + pd.to_timedelta(np.where(ctas == 1, 1, rng.exponential(8, n)), unit="m")

    # ------------------------------------------------------------ inpatient demand (non-ED)
    # Elective + direct admissions sized so the census sits near each facility's baseline occupancy.
    mean_los = 7.6   # mean of the simulated LOS distribution (lognormal + age effect)
    beds_day = _beds_by_day(days)
    ed_admit_rate = np.array([((p_admit * 0.97)[fi == i]).sum() / len(days) for i in range(nf)])
    target = np.array([f.occupancy * f.beds / mean_los for f in C.FACILITIES])
    non_ed = np.maximum(target - ed_admit_rate, 0.15 * target)
    el_rows = []
    season_d = 1 + 0.05 * np.cos(2 * np.pi * (days.day_of_year.values - 20) / 365.25)
    for i in range(nf):
        weekday = days.day_of_week.values < 5
        lam_el = non_ed[i] * 0.45 * 7 / 5 * weekday           # elective surgery, weekdays only
        lam_dir = non_ed[i] * 0.55 * season_d                 # direct admissions / transfers in
        for lam, src in ((lam_el, "Elective"), (lam_dir, "Direct")):
            k = rng.poisson(lam)
            d = np.repeat(days.values, k)
            el_rows.append(pd.DataFrame({"fac": i, "admit_ts": pd.DatetimeIndex(d) + pd.to_timedelta(
                rng.uniform(7 * 3600, 17 * 3600, k.sum()), unit="s"), "admit_source": src}))
    non_ed_adm = pd.concat(el_rows, ignore_index=True)
    ne_zone = zone_of_fac[non_ed_adm.fac.values]
    ne_pidx = _sample_patients(rng, pts, ne_zone, extra_weight=1 + (2025 - pts.birth_year.values > 55))
    ne_age = np.clip(non_ed_adm.admit_ts.dt.year.values - pts.birth_year.values[ne_pidx], 0, 105)
    ne_dx = np.where(non_ed_adm.admit_source.values == "Elective", "Elective surgery",
                     rng.choice([d for d in C.DX_GROUPS if d != "Elective surgery"], len(non_ed_adm)))

    # ------------------------------------------------------------ ED timings
    is_admit_prov = u < p_admit
    occ_prov = np.ones((len(days), nf))   # refined below
    day_idx = ((arrival.normalize() - pd.Timestamp(C.START)).days).values

    # First pass census: non-ED stays + provisional ED admissions (admitted ~ 8h after arrival)
    ed_dx = np.array([C.COMPLAINT_TO_DX[c] for c in complaint])
    swap = rng.random(n) < 0.2
    ed_dx[swap] = rng.choice([d for d in C.DX_GROUPS if d != "Elective surgery"], swap.sum())
    ed_los = _los_days(rng, ed_dx, age)
    ne_los = _los_days(rng, ne_dx, ne_age)
    prov_start = np.concatenate([(arrival + pd.Timedelta(hours=8))[is_admit_prov], non_ed_adm.admit_ts.values])
    prov_end = pd.DatetimeIndex(prov_start) + pd.to_timedelta(np.concatenate([ed_los[is_admit_prov], ne_los]), unit="D")
    census = _daily_census(np.concatenate([fi[is_admit_prov], non_ed_adm.fac.values]), prov_start, prov_end, days)
    occ_prov = census / beds_day
    occ = occ_prov[np.clip(day_idx, 0, len(days) - 1), fi]

    pit = C.EVENTS["physician_in_triage"]
    pit_fac = list(codes).index(pit["facility"])
    pit_on = (fi == pit_fac) & (arrival >= pit["date"]) & (ctas >= 3)
    med_pia = np.array([0] + [C.CTAS_PIA_MEDIAN_MIN[c] for c in C.CTAS])[ctas]
    med_pia = med_pia * crowd ** 1.25 * (1 + 2.0 * np.clip(occ - 0.95, 0, None)) * np.where(pit_on, pit["wait_factor"], 1)
    wait_min = np.exp(np.log(med_pia) + 0.65 * rng.standard_normal(n))
    lwbs = (ctas >= 3) & (rng.random(n) < _sigmoid(-5.5 + 0.016 * wait_min))
    pia_ts = triage_ts + pd.to_timedelta(wait_min, unit="m")

    deceased = (ctas == 1) & (rng.random(n) < 0.03) & ~lwbs
    transfer = ~lwbs & ~deceased & (rng.random(n) < 0.012)
    admitted = is_admit_prov & ~lwbs & ~deceased & ~transfer
    discharged = ~(lwbs | deceased | transfer | admitted)

    treat_med = np.array([0, 300, 240, 170, 95, 65])[ctas]
    treat = np.exp(np.log(treat_med) + 0.6 * rng.standard_normal(n))
    dta_ts = pia_ts + pd.to_timedelta(np.exp(np.log(250) + 0.5 * rng.standard_normal(n)), unit="m")
    board_med = 75 * np.exp(6.0 * (occ - 0.95))
    boarding = np.exp(np.log(np.clip(board_med, 15, 900)) + 0.8 * rng.standard_normal(n))

    departure = np.where(discharged, pia_ts + pd.to_timedelta(treat, unit="m"), pd.NaT)
    departure = pd.DatetimeIndex(departure)
    departure = departure.where(~admitted, dta_ts + pd.to_timedelta(boarding, unit="m"))
    departure = departure.where(~transfer, pia_ts + pd.to_timedelta(np.exp(np.log(240) + 0.5 * rng.standard_normal(n)), unit="m"))
    departure = departure.where(~deceased, pia_ts + pd.Timedelta(minutes=110))
    departure = departure.where(~lwbs, triage_ts + pd.to_timedelta(wait_min * rng.uniform(0.3, 0.9, n), unit="m"))
    disposition = np.select([lwbs, deceased, transfer, admitted], ["LWBS", "DECEASED", "TRANSFERRED", "ADMITTED"], "DISCHARGED")

    ed = pd.DataFrame({
        "fac": fi, "patient_idx": pidx, "arrival_ts": arrival, "triage_ts": triage_ts, "ctas_level": ctas,
        "arrival_mode": np.where(ambulance, "Ambulance", "Walk-in"), "chief_complaint_group": complaint,
        "pia_ts": pd.DatetimeIndex(pia_ts).where(~lwbs), "decision_to_admit_ts": pd.DatetimeIndex(dta_ts).where(admitted),
        "departure_ts": departure, "disposition": disposition, "_dx": ed_dx, "_los": ed_los, "_age": age,
    })

    # ------------------------------------------------------------ admissions (ED + non-ED)
    adm_ed = ed[ed.disposition == "ADMITTED"]
    adm = pd.concat([
        pd.DataFrame({"fac": adm_ed.fac.values, "patient_idx": adm_ed.patient_idx.values,
                      "admit_ts": adm_ed.departure_ts.values, "admit_source": "ED", "_ed_row": adm_ed.index.values,
                      "diagnosis_group": adm_ed._dx.values, "_los": adm_ed._los.values, "_age": adm_ed._age.values}),
        pd.DataFrame({"fac": non_ed_adm.fac.values, "patient_idx": ne_pidx, "admit_ts": non_ed_adm.admit_ts.values,
                      "admit_source": non_ed_adm.admit_source.values, "_ed_row": -1, "diagnosis_group": ne_dx,
                      "_los": ne_los, "_age": ne_age}),
    ], ignore_index=True)
    adm["discharge_ts"] = adm.admit_ts + pd.to_timedelta(adm._los, unit="D")
    a_age = adm._age.values
    disp_p = np.column_stack([
        0.70 - 0.25 * (a_age >= 75), 0.14 + 0.12 * (a_age >= 75), 0.02 + 0.08 * (a_age >= 80),
        np.full(len(adm), 0.05), 0.01 + 0.04 * (a_age >= 80), np.full(len(adm), 0.02)])
    disp_p = disp_p / disp_p.sum(axis=1, keepdims=True)
    cum = disp_p.cumsum(axis=1)
    pick = (rng.random(len(adm))[:, None] > cum).sum(axis=1)
    adm["discharge_disposition"] = np.array(["Home", "Home with support", "Long-term care", "Transfer", "Died", "Left against advice"])[pick]

    # ------------------------------------------------------------ 30-day readmissions
    hi_fac = list(codes).index(C.EVENTS["high_readmission_facility"]["facility"])
    eligible = ~adm.discharge_disposition.isin(["Died", "Transfer"]).values & (adm.discharge_ts < pd.Timestamp(C.END) - pd.Timedelta(days=1)).values
    base = np.array([C.DX_GROUPS[d][2] for d in adm.diagnosis_group])
    chronic_a = pts.chronic_conditions.values[adm.patient_idx.values]
    logit = (base + 0.012 * (a_age - 60) + 0.22 * chronic_a + 0.05 * np.minimum(adm._los.values, 20)
             + 0.6 * (adm.discharge_disposition.values == "Left against advice")
             + 0.15 * (adm.discharge_ts.dt.day_of_week.values >= 4)
             + np.where(adm.fac.values == hi_fac, C.EVENTS["high_readmission_facility"]["logit_shift"], 0))
    readmit = eligible & (rng.random(len(adm)) < _sigmoid(logit))
    r = adm[readmit]
    gap = np.minimum(0.5 + rng.gamma(1.2, 6.0, len(r)), 29.5)
    r_arrival = r.discharge_ts + pd.to_timedelta(gap, unit="D")
    keep = (r_arrival <= pd.Timestamp(C.END) + pd.Timedelta(hours=20)).values
    r, r_arrival = r[keep], r_arrival[keep]
    m = len(r)
    r_occ = occ_prov[np.clip((r_arrival.dt.normalize() - pd.Timestamp(C.START)).dt.days.values, 0, len(days) - 1), r.fac.values]
    r_ctas = rng.choice([2, 3], m, p=[0.45, 0.55])
    r_tri = r_arrival + pd.to_timedelta(rng.exponential(8, m), unit="m")
    r_pia = r_tri + pd.to_timedelta(np.exp(np.log(np.array([0, 4, 22, 50])[r_ctas]) + 0.65 * rng.standard_normal(m)), unit="m")
    r_dta = r_pia + pd.to_timedelta(np.exp(np.log(250) + 0.5 * rng.standard_normal(m)), unit="m")
    r_dep = r_dta + pd.to_timedelta(np.exp(np.log(np.clip(75 * np.exp(6 * (r_occ - 0.95)), 15, 900)) + 0.8 * rng.standard_normal(m)), unit="m")
    r_dx = np.where(rng.random(m) < 0.6, r.diagnosis_group.values,
                    rng.choice([d for d in C.DX_GROUPS if d != "Elective surgery"], m))
    r_dx = np.where(r_dx == "Elective surgery", "Other medical", r_dx)
    r_age = r._age.values
    r_ed = pd.DataFrame({
        "fac": r.fac.values, "patient_idx": r.patient_idx.values, "arrival_ts": r_arrival.values, "triage_ts": r_tri.values,
        "ctas_level": r_ctas, "arrival_mode": np.where(rng.random(m) < 0.45, "Ambulance", "Walk-in"),
        "chief_complaint_group": rng.choice(C.COMPLAINTS, m), "pia_ts": r_pia.values, "decision_to_admit_ts": r_dta.values,
        "departure_ts": r_dep.values, "disposition": "ADMITTED", "_dx": r_dx, "_los": _los_days(rng, r_dx, r_age), "_age": r_age,
    })
    ed = pd.concat([ed, r_ed], ignore_index=True)
    r_adm = pd.DataFrame({"fac": r_ed.fac.values, "patient_idx": r_ed.patient_idx.values, "admit_ts": r_ed.departure_ts.values,
                          "admit_source": "ED", "_ed_row": np.arange(len(ed) - m, len(ed)), "diagnosis_group": r_dx,
                          "_los": r_ed._los.values, "_age": r_age})
    r_adm["discharge_ts"] = r_adm.admit_ts + pd.to_timedelta(r_adm._los, unit="D")
    r_adm["discharge_disposition"] = rng.choice(["Home", "Home with support", "Long-term care", "Died"], m, p=[0.6, 0.27, 0.08, 0.05])
    adm = pd.concat([adm, r_adm], ignore_index=True)

    # ------------------------------------------------------------ identifiers and tidy source tables
    ed = ed.sort_values("arrival_ts").reset_index(drop=True)
    ed["visit_id"] = [f"V{i:08d}" for i in range(1, len(ed) + 1)]
    adm = adm.sort_values("admit_ts").reset_index(drop=True)
    adm["admission_id"] = [f"A{i:08d}" for i in range(1, len(adm) + 1)]
    # ED rows are matched to admissions by (patient, facility, departure == admit_ts)
    key_ed = ed[ed.disposition == "ADMITTED"][["patient_idx", "fac", "departure_ts", "visit_id"]]
    adm = adm.merge(key_ed.rename(columns={"departure_ts": "admit_ts", "visit_id": "ed_visit_id"}),
                    on=["patient_idx", "fac", "admit_ts"], how="left")
    adm = adm.drop_duplicates("admission_id")

    ed_out = pd.DataFrame({
        "visit_id": ed.visit_id, "facility_code": codes[ed.fac], "patient_id": pts.patient_id.values[ed.patient_idx],
        "arrival_ts": ed.arrival_ts, "triage_ts": ed.triage_ts, "ctas_level": ed.ctas_level.astype(int),
        "arrival_mode": ed.arrival_mode, "chief_complaint_group": ed.chief_complaint_group,
        "physician_assessment_ts": ed.pia_ts, "decision_to_admit_ts": ed.decision_to_admit_ts,
        "departure_ts": ed.departure_ts, "disposition": ed.disposition,
    })
    adm_out = pd.DataFrame({
        "admission_id": adm.admission_id, "facility_code": codes[adm.fac], "patient_id": pts.patient_id.values[adm.patient_idx],
        "admit_ts": adm.admit_ts, "discharge_ts": adm.discharge_ts, "admit_source": adm.admit_source,
        "ed_visit_id": adm.ed_visit_id, "diagnosis_group": adm.diagnosis_group,
        "discharge_disposition": adm.discharge_disposition,
    })
    end_ts = pd.Timestamp(C.END) + pd.Timedelta(days=1)
    adm_out = adm_out[adm_out.admit_ts < end_ts]
    ed_out = ed_out[ed_out.arrival_ts < end_ts]
    used = pd.unique(pd.concat([ed_out.patient_id, adm_out.patient_id]))
    pts_out = pts[pts.patient_id.isin(used)].drop(columns="_weight")

    truth = _write_batches(rng, out_dir, ed_out, adm_out, pts_out, _facility_history())
    truth |= {"events": C.EVENTS, "rows": {"ed_visits": len(ed_out), "admissions": len(adm_out), "patients": len(pts_out)},
              "readmissions_planted": int(m), "start": C.START, "end": C.END}
    (out_dir / "_truth.json").write_text(json.dumps(truth, indent=2, default=str))
    return truth


def _write_batches(rng, out_dir, ed, adm, pts, fac_hist) -> dict:
    """Split into monthly landing batches with incomplete-then-corrected records."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    months = pd.period_range(C.START, C.END, freq="M")
    batch_end = {p: (p.end_time.floor("s")) for p in months}

    ed = ed.copy()
    ed["_batch"] = ed.arrival_ts.dt.to_period("M")
    ed["_dep_batch"] = ed.departure_ts.dt.to_period("M")
    spans = ed._dep_batch > ed._batch                  # still in the ED at month end
    fix_ctas = rng.random(len(ed)) < 0.004             # triage level corrected later
    adm = adm.copy()
    adm["_batch"] = adm.admit_ts.dt.to_period("M")
    adm["_dis_batch"] = adm.discharge_ts.dt.to_period("M")

    first_seen = pd.concat([ed[["patient_id", "arrival_ts"]].rename(columns={"arrival_ts": "ts"}),
                            adm[["patient_id", "admit_ts"]].rename(columns={"admit_ts": "ts"})]).groupby("patient_id").ts.min()
    pts = pts.merge(first_seen.dt.to_period("M").rename("_batch"), left_on="patient_id", right_index=True)

    con = duckdb.connect()
    n_versions = {"ed_v2_completed": 0, "ed_v2_ctas_fix": 0, "adm_v2_discharged": 0}
    for p in months:
        d = out_dir / str(p)
        d.mkdir(parents=True, exist_ok=True)
        ext = batch_end[p]
        # ---- ED visits: new arrivals (v1, possibly incomplete) + completions/corrections of earlier visits (v2)
        new = ed[ed._batch == p].copy()
        inc = spans[new.index]
        new.loc[inc, ["departure_ts", "decision_to_admit_ts"]] = pd.NaT
        new.loc[inc, "disposition"] = "IN_DEPARTMENT"
        wrong = fix_ctas[new.index] & (new._dep_batch < months[-1])
        new.loc[wrong, "ctas_level"] = np.clip(new.loc[wrong, "ctas_level"] + rng.choice([-1, 1], wrong.sum()), 1, 5)
        new["record_version"] = 1
        prev = ed[((spans | fix_ctas) & (ed._batch < p) & (ed._batch == p - 1))].copy()
        prev["record_version"] = 2
        n_versions["ed_v2_completed"] += int(spans[prev.index].sum())
        n_versions["ed_v2_ctas_fix"] += int((fix_ctas[prev.index] & ~spans[prev.index]).sum())
        out = pd.concat([new, prev])
        out["extracted_at"] = ext
        out = out.drop(columns=["_batch", "_dep_batch"])
        # ---- admissions: new admissions (discharge unknown if still in hospital) + discharges of earlier ones
        a_new = adm[adm._batch == p].copy()
        still = a_new._dis_batch > p
        a_new.loc[still, "discharge_ts"] = pd.NaT
        a_new.loc[still, "discharge_disposition"] = None
        a_new["record_version"] = 1
        a_prev = adm[(adm._batch < p) & (adm._dis_batch == p)].copy()
        a_prev["record_version"] = 2
        n_versions["adm_v2_discharged"] += len(a_prev)
        a_out = pd.concat([a_new, a_prev]).drop(columns=["_batch", "_dis_batch"])
        a_out["extracted_at"] = ext
        # ---- reference data: full facility snapshot as of batch end; new patients
        f_snap = (fac_hist[pd.to_datetime(fac_hist.valid_from) <= ext].sort_values("valid_from")
                  .groupby("facility_code").tail(1).drop(columns="valid_from"))
        f_snap = f_snap.merge(
            fac_hist.groupby("facility_code").apply(
                lambda g, ext=ext: g[pd.to_datetime(g.valid_from) <= ext].valid_from.max(), include_groups=False
            ).rename("updated_at"), left_on="facility_code", right_index=True)
        f_snap["extracted_at"] = ext
        p_out = pts[pts._batch == p].drop(columns="_batch").assign(extracted_at=ext)
        for name, df in (("ed_visits", out), ("admissions", a_out), ("facilities", f_snap), ("patients", p_out)):
            df = df.copy()   # source systems record whole seconds
            for c in df.select_dtypes(include=["datetime64[ns]", "datetime64[us]"]).columns:
                df[c] = df[c].dt.floor("s")
            con.register("df", df)
            con.execute(f"COPY df TO '{d / (name + '.parquet')}' (FORMAT PARQUET)")
            con.unregister("df")
    return {"batches": [str(p) for p in months], "late_records": n_versions}


if __name__ == "__main__":
    import time
    t0 = time.time()
    print(json.dumps(generate(), indent=2, default=str))
    print(f"{time.time() - t0:.1f}s")
