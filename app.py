from __future__ import annotations

import os
from flask import Flask, flash, redirect, render_template, request, url_for

from state_manager import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_STATE_DIR,
    load_config,
    load_state,
    save_config,
    save_state,
)
from sync import run_sync_all

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(32)


@app.route("/", methods=["GET"])
def index():
    tz_name, default_interval, profiles = load_config(DEFAULT_CONFIG_PATH)
    selected_id = request.args.get("profile") or (profiles[0].id if profiles else "")
    selected_profile = next((p for p in profiles if p.id == selected_id), profiles[0] if profiles else None)

    state = None
    if selected_profile:
        state = load_state(selected_profile.id, selected_profile.grupa_id, DEFAULT_STATE_DIR)

    return render_template(
        "index.html",
        timezone_name=tz_name,
        default_interval=default_interval,
        profiles=profiles,
        selected_profile=selected_profile,
        state=state,
    )


@app.route("/profile/<profile_id>/settings", methods=["POST"])
def update_settings(profile_id: str):
    tz_name, default_interval, profiles = load_config(DEFAULT_CONFIG_PATH)
    target = next((p for p in profiles if p.id == profile_id), None)
    if not target:
        flash(f"Nie znaleziono profilu '{profile_id}'.", "error")
        return redirect(url_for("index"))

    try:
        interval = int(request.form.get("interval_hours", target.interval_hours))
        target.interval_hours = max(1, interval)
    except ValueError:
        flash("Nieprawidłowa wartość interwału.", "error")
        return redirect(url_for("index", profile=profile_id))

    target.enabled = request.form.get("enabled") == "on"
    save_config(profiles, tz_name, default_interval, DEFAULT_CONFIG_PATH)
    flash(f"Zapisano ustawienia dla profilu {target.label}.", "success")
    return redirect(url_for("index", profile=profile_id))


@app.route("/profile/<profile_id>/sync", methods=["POST"])
def trigger_sync(profile_id: str):
    dry_run = request.form.get("dry_run") == "on"
    scraper_mode = request.form.get("scraper_mode") or "planwat"

    if scraper_mode in {"mock", "fixture"} and not dry_run:
        flash("Tryby Mock i Fixture są dostępne wyłącznie w Dry run, aby nie nadpisywać prawdziwego kalendarza danymi testowymi.", "error")
        return redirect(url_for("index", profile=profile_id))

    results = run_sync_all(
        config_path=DEFAULT_CONFIG_PATH,
        state_dir=DEFAULT_STATE_DIR,
        profile_id=profile_id,
        force=True,
        dry_run=dry_run,
        scraper_mode=scraper_mode,
    )
    res = results[0]
    if res.error:
        flash(f"Błąd synchronizacji ({res.label}): {res.error}", "error")
    else:
        mode_tag = " [DRY RUN]" if dry_run else ""
        flash(
            f"Synchronizacja{mode_tag} dla {res.label}: "
            f"+{res.added} dodano, ~{res.updated} zmieniono, -{res.removed} usunięto, "
            f"{res.unchanged} bez zmian.",
            "success",
        )
    return redirect(url_for("index", profile=profile_id))


@app.route("/profile/<profile_id>/clear-deleted", methods=["POST"])
def clear_deleted_slots(profile_id: str):
    _, _, profiles = load_config(DEFAULT_CONFIG_PATH)
    target = next((p for p in profiles if p.id == profile_id), None)
    if not target:
        flash(f"Nie znaleziono profilu '{profile_id}'.", "error")
        return redirect(url_for("index"))

    state = load_state(target.id, target.grupa_id, DEFAULT_STATE_DIR)
    count = len(state.get("deleted_slots", []))
    state["deleted_slots"] = []
    save_state(state, DEFAULT_STATE_DIR)
    flash(f"Wyczyszczono {count} zablokowanych terminów dla {target.label}.", "success")
    return redirect(url_for("index", profile=profile_id))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
