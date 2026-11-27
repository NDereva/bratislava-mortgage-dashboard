"""Local mortgage and household cash-flow dashboard for Bratislava."""

import argparse
import calendar
import json
import math
import sys
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "settings.json"
LIVING = ("groceries", "transit", "services", "leisure", "other_living")
MAX_MONEY = 100_000_000


def read_settings():
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def configured_fields(settings):
    return {
        key: spec
        for group in settings["groups"].values()
        for key, spec in group["fields"].items()
    }


def validated_values(settings, overrides):
    fields = configured_fields(settings)
    if not isinstance(overrides, dict) or set(overrides).difference(fields):
        raise ValueError("Запрос содержит неизвестные параметры.")
    values = {}
    for key, spec in fields.items():
        value = overrides.get(key, spec["value"])
        kind = spec["kind"]
        if value is None and spec.get("optional"):
            values[key] = None
            continue
        if kind in {"number", "integer"}:
            valid = type(value) in {int, float} and (
                spec.get("min", 0) <= value <= spec.get("max", MAX_MONEY)
            )
            if valid and kind == "integer":
                valid = value == int(value)
                value = int(value)
        elif kind == "bool":
            valid = type(value) is bool
        elif kind == "select":
            valid = isinstance(value, str) and value in spec["options"]
        else:
            raw = value + "-01" if kind == "month" and isinstance(value, str) else value
            try:
                parsed = date.fromisoformat(raw)
                max_year = 2120 if key == "birth" else 2100
                valid = parsed.isoformat() == raw and 2020 <= parsed.year <= max_year
            except (TypeError, ValueError):
                valid = False
        if not valid:
            raise ValueError(f"Проверьте поле «{spec['label']}».")
        values[key] = value
    for who, label in (("my", "своей зарплаты"), ("her", "зарплаты девушки")):
        if values.get(f"{who}_salary") is None and values.get(f"{who}_gross") is None:
            raise ValueError(f"Укажите брутто или ручное нетто для {label}.")
    return values


def add_months(day, count):
    year_offset, month = divmod(day.month - 1 + count, 12)
    year = day.year + year_offset
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def overlap(start, end, from_day, until_day):
    return max(0, (min(end, until_day) - max(start, from_day)).days)


def annuity(balance, rate, months):
    if rate == 0:
        return balance / months
    return balance * rate / -math.expm1(-months * math.log1p(rate))


def loan_schedule(p, principal, use_relief):
    months = 12 * p["term_years"]
    if not principal:
        return []
    balance = principal
    fixed = min(p["fixed_months"], months)
    start = p["relief_start"] - 1
    end = min(start + p["relief_months"], months - 1)
    relief = use_relief and p["relief"] != "standard" and start < end
    schedule = []
    for index in range(months):
        yearly = p["rate_pct"] if index < fixed else p["refix_pct"]
        rate = yearly / 1200
        if index == 0 or index == fixed or (relief and index == end):
            regular = annuity(balance, rate, months - index)
        interest = balance * rate
        due = balance + interest
        payment = regular
        if relief and start <= index < end:
            payment = interest if p["relief"] == "interest" else regular * p["relief_pct"] / 100
        payment = due if index == months - 1 else min(payment, due)
        balance = max(0, due - payment)
        schedule.append({
            "payment": payment, "interest": interest, "balance": balance,
            "rate": yearly, "relief": relief and start <= index < end,
        })
    return schedule


def maternity_daily(p, start, warnings):
    if not p["maternity_eligible"]:
        return 0
    if start.year > 2027 and p["maternity_manual"] is None:
        warnings.append("Для materské после 2027 применён лимит DVZ за 2027 год.")
    year = 2026 if start.year <= 2026 else 2027
    max_dvz = p[f"dvz_{year}"]
    factor = p["maternity_rate"] / 100
    if p["maternity_manual"] is not None:
        if p["maternity_manual"] > max_dvz * factor * 30 + 0.10:
            warnings.append("Ручное materské превышает расчётный лимит за 30 дней. В сценарии использован ручной ввод.")
        return p["maternity_manual"] / 30
    dvz = p["maternity_dvz"]
    if dvz is None and p["her_gross"] is None:
        warnings.append("Materské принято за €0. Укажите сумму за 30 дней, DVZ или брутто.")
        return 0
    if dvz is None:
        days = 366 if calendar.isleap(start.year - 1) else 365
        dvz = p["her_gross"] * 12 / days
    return min(dvz, max_dvz) * factor


def loss_month(number, enabled, start, duration):
    return number - start + 1 if enabled and start <= number < start + duration else 0


def net_salary_2026(gross):
    social = min(gross, 16_764) * 0.094
    health = gross * 0.05
    annual_base = (gross - social - health) * 12
    allowance = 5_966.73 if annual_base <= 26_367.26 else max(0, (50_234.18 - annual_base) / 4)
    taxable = max(0, annual_base - allowance)
    tax = 0
    lower = 0
    for upper, rate in ((43_983.32, 0.19), (60_349.21, 0.25), (75_010.32, 0.30), (math.inf, 0.35)):
        tax += max(0, min(upper, taxable) - lower) * rate
        lower = upper
    return round(gross - social - health - tax / 12, 2)


def my_unemployment_dvz(p, first_month):
    if p["my_loss_dvz"] is not None:
        return p["my_loss_dvz"]
    gross = p.get("my_gross")
    if gross is None:
        return 0
    started = add_months(date.fromisoformat(first_month + "-01"), p["my_loss_start"] - 1)
    cap = 100.2083 if started < date(2026, 7, 1) else 106.5206
    days = (started - add_months(started, -24)).days
    return min(math.ceil(gross * 24 / days * 10_000) / 10_000, cap)


def unemployment(p, who, age, days):
    if 1 <= age <= 6:
        amount = p[f"{who}_loss_dvz"] * days * p[f"unemployment_rate_{age}"] / 100
        return math.ceil(amount * 10 - 1e-9) / 10
    return 0


def annual_expenses(p, month):
    key = {1: "annual_medical", 8: "annual_vacation"}.get(month.month)
    if key and (amount := p.get(key, 0)):
        return {key: amount}
    return {}


def monthly_living_cost(p):
    return sum(p[key] for key in LIVING) + p.get("clothing", 0)


def debt_reserve(p, elapsed_months):
    duration = p.get("other_debt_months")
    reserve_months = p["emergency_months"]
    if duration is not None:
        reserve_months = min(reserve_months, max(0, duration - elapsed_months))
    return p["other_debt"] * reserve_months


def monthly_budget(p, loan, daily, leave_start, maternity_end, return_day, birth, *, rent=None):
    first = date.fromisoformat(p["first_month"] + "-01")
    birth_month = birth.replace(day=1)
    three_years = add_months(birth, 36)
    living = monthly_living_cost(p)
    debt_months = p.get("other_debt_months")
    car = p["car_running"] if p["car"] else 0
    leave_plan = p["leave_active"]
    no_work = p["plan"] == "no_work"
    cumulative = 0
    rows = []
    for index in range(p["horizon"]):
        n = index + 1
        month = add_months(first, index)
        next_month = add_months(month, 1)
        days = (next_month - month).days
        born = p["child"] and month >= birth_month
        leave_days = overlap(month, next_month, leave_start, return_day) if leave_plan else 0
        paid_days = overlap(month, next_month, leave_start, maternity_end) if daily > 0 else 0
        mine = loss_month(n, p["my_loss"], p["my_loss_start"], p["my_loss_length"])
        hers = loss_month(n, p["her_loss"] or no_work, p["her_loss_start"], p["her_loss_length"])
        my_salary = 0 if mine else p["my_salary"]
        her_salary = 0 if no_work or hers else p["her_salary"] * (days - leave_days) / days
        maternity = math.ceil(paid_days * daily * 10 - 1e-9) / 10
        parental = 0
        if born and p["parental_eligible"] and month < three_years:
            band = "higher" if daily > 0 and month >= maternity_end.replace(day=1) else "base"
            year = 2026 if month.year <= 2026 else 2027
            parental = p[f"parental_{year}_{band}"]
            if paid_days == days:
                parental = max(0, parental - maternity)
        bonus_salary = my_salary if p["tax_recipient"] == "me" else her_salary
        allowance = p["child_allowance"] if born else 0
        tax_bonus = p["tax_bonus"] if born and bonus_salary > 0 and month < add_months(birth, 180) else 0
        birth_grant = p["birth_grant"] if p["child"] and month == add_months(birth_month, p["grant_delay"]) else 0
        refund = p["tax_refund"] if n == p["refund_month"] else 0
        income = {
            "my_salary": my_salary, "her_salary": her_salary, "maternity": maternity,
            "parental": parental, "child_allowance": allowance, "tax_bonus": tax_bonus,
            "my_unemployment": unemployment(p, "my", mine, days),
            "her_unemployment": 0 if leave_days else unemployment(p, "her", hers, days),
            "birth_grant": birth_grant, "tax_refund": refund,
        }
        stressed = mine or hers or leave_days or no_work
        invest = p["investing"] == "always" or (p["investing"] == "pause" and not stressed)
        loan_month = loan[index] if index < len(loan) else None
        expenses = {
            **annual_expenses(p, month),
            "living": living, "owner_cost": p["owner_cost"],
            "other_debt": p["other_debt"] if debt_months is None or index < debt_months else 0,
            "child_cost": p["child_cost"] if born else 0,
            "child_upfront": p["child_upfront"] if p["child"] and month == birth_month else 0,
            "car_running": car,
            **({"rent": rent} if rent is not None else {"mortgage": loan_month["payment"] if loan_month else 0}),
            "pension": p["pension"] if invest else 0, "etf": p["etf"] if invest else 0,
        }
        total_in = sum(income.values())
        total_out = sum(expenses.values())
        flow = total_in - total_out
        cumulative += flow
        phase = "Оба работают"
        if no_work:
            phase = "Девушка без работы"
        elif paid_days:
            phase = "Materské"
        elif leave_days:
            phase = "Rodičovský" if parental else "Отпуск без выплаты"
        elif hers:
            phase = "Временная потеря её работы"
        if mine:
            phase = "Я без работы" if phase == "Оба работают" else phase + " · моя потеря работы"
        rows.append({
            "month": month.isoformat()[:7], "phase": phase, "flow": flow,
            "cumulative": cumulative, "income": income, "expenses": expenses,
            "total_in": total_in, "total_out": total_out,
            "debt": loan_month["balance"] if loan_month else 0,
            "relief": loan_month["relief"] if loan_month else False,
        })
    return rows


def maternity_calendar(p, warnings):
    birth = date.fromisoformat(p["birth"]).replace(day=1)
    leave_start = birth - timedelta(days=p["lead_days"])
    daily = maternity_daily(p, leave_start, warnings) if p["leave_active"] else 0
    maternity_end = leave_start + timedelta(weeks=p["maternity_weeks"])
    return_day = add_months(birth, p["return_months"])
    if daily > 0:
        return_day = max(return_day, maternity_end)
    if p["leave_active"] and not p["maternity_eligible"]:
        warnings.append("В сценарии декрета право на materské выключено.")
    return daily, leave_start, maternity_end, return_day, birth


def savings_projection(p, upfront, living, car, payment, calendar_dates):
    start = date.fromisoformat(p["savings_start"] + "-01")
    reserve_monthly = living + car + p["owner_cost"] + payment
    regular_reserve = p["emergency_months"] * reserve_monthly
    debt = debt_reserve(p, 0)
    reserve = regular_reserve + debt
    target_cents = round((upfront + reserve) * 100)
    capital = p["capital"]
    rows = []
    status, months = "missing_inputs", None
    if capital is not None:
        cash_cents = round(capital * 100)
        if cash_cents >= target_cents:
            status, months = "ready", 0
        elif p["rent"] is None:
            status = "missing_rent"
        else:
            rental = dict(p, first_month=p["savings_start"], owner_cost=0, car=False, tax_refund=0)
            for index, row in enumerate(monthly_budget(rental, [], *calendar_dates, rent=p["rent"]), 1):
                flow_cents = round(row["flow"] * 100)
                cash_cents += flow_cents
                row.update(housing="rent", flow=flow_cents / 100, cumulative=cash_cents / 100)
                rows.append(row)
                debt = debt_reserve(p, index)
                reserve = regular_reserve + debt
                target_cents = round((upfront + reserve) * 100)
                if cash_cents >= target_cents:
                    status, months = "ready", index
                    break
            else:
                status = "beyond_horizon" if any(row["flow"] > 0 for row in rows) else "no_surplus"
    return ({
        "status": status, "target": target_cents / 100, "reserve": reserve,
        "reserve_monthly": reserve_monthly,
        "reserve_debt": debt,
        "remaining": None if capital is None else max(0, target_cents - round(capital * 100)) / 100,
        "months": months,
        "purchase_month": None if months is None else add_months(start, months).isoformat()[:7],
    }, rows)


def forecast_timeline(p, savings, purchase_costs, loan, calendar_dates, rows):
    if savings["status"] in {"missing_inputs", "missing_rent"}:
        return None
    if savings["purchase_month"] is None:
        return rows

    upfront = sum(purchase_costs.values())
    cash = (rows[-1]["cumulative"] if rows else round(p["capital"] * 100) / 100) - upfront
    owner = dict(p, first_month=savings["purchase_month"],
                 my_loss_start=p["my_loss_start"] - savings["months"])
    duration = p.get("other_debt_months")
    if duration is not None:
        owner["other_debt_months"] = max(0, duration - savings["months"])
    for index, row in enumerate(monthly_budget(owner, loan, *calendar_dates)):
        if index == 0:
            row.update(housing="purchase", purchase_costs=purchase_costs, cash_after_purchase=cash)
            row["total_out"] += upfront
            row["flow"] -= upfront
        else:
            row["housing"] = "owner"
        # The purchase costs are already reflected in cash at the start of ownership.
        row["cumulative"] = cash + row["cumulative"]
        rows.append(row)
    return rows


def calculate(values, include_forecast=True):
    p = dict(values)
    refix_stress = p.get("refix_stress", False)
    if not refix_stress:
        p["refix_pct"] = p["rate_pct"]
    for who in ("my", "her"):
        key = f"{who}_salary"
        if p[key] is None:
            p[key] = net_salary_2026(p[f"{who}_gross"])
    p["my_loss_dvz"] = my_unemployment_dvz(values, p["first_month"])
    p["leave_active"] = p["child"] and p["plan"] == "leave"
    warnings = []
    principal = p["price"] * (1 - p["down_pct"] / 100)
    base = loan_schedule(p, principal, False)
    loan = base if p["relief"] == "standard" else loan_schedule(p, principal, True)
    fixed = min(p["fixed_months"], len(loan))
    payment = base[0]["payment"] if base else 0
    refix = loan[fixed]["payment"] if 0 < fixed < len(loan) else None
    end_relief = next((i for i in range(1, len(loan)) if loan[i - 1]["relief"] and not loan[i]["relief"]), None)
    interests = sum(row["interest"] for row in loan)
    base_interests = sum(row["interest"] for row in base)
    financed_value = min(p["price"], p["valuation"] or p["price"])
    ltv = 100 * principal / financed_value
    purchase_costs = {"down_payment": p["price"] - principal, "closing": p["closing"], "furnishing": p["furnishing"]}
    if p["car"] and p["car_upfront"]:
        purchase_costs["car_upfront"] = p["car_upfront"]
    upfront = sum(purchase_costs.values())
    living = monthly_living_cost(p)
    car = p["car_running"] if p["car"] else 0
    essentials = living + p["owner_cost"] + payment
    essentials += p["child_cost"] if p["child"] else 0
    essentials += car
    emergency = p["emergency_months"] * essentials + debt_reserve(p, 0)

    daily, leave_start, maternity_end, return_day, birth = maternity_calendar(p, warnings)
    rows = monthly_budget(p, loan, daily, leave_start, maternity_end, return_day, birth)
    worst = min(range(len(rows)), key=lambda i: rows[i]["flow"])
    deficit = -min(0, *(row["cumulative"] for row in rows))
    peak = drawdown = 0
    for row in rows:
        peak = max(peak, row["cumulative"])
        drawdown = max(drawdown, peak - row["cumulative"])
    if any(row["month"] >= "2027-01" and row["income"]["parental"] for row in rows):
        warnings.append("Ставки rodičovský на 2027 в файле исходно взяты из проекта LP/2026/511. После 2027 применяются те же настройки.")
    if p["relief"] != "standard" and end_relief is None:
        warnings.append("Послабление не попало в график. Проверьте срок кредита и первый месяц послабления.")
    elif end_relief is not None:
        relief_count = sum(row["relief"] for row in loan)
        if relief_count < p["relief_months"]:
            warnings.append(
                f"Послабление сокращено: запрошено {p['relief_months']} мес., "
                f"в графике {relief_count} мес. В последний месяц кредит погашается полностью."
            )
    required = upfront + emergency + deficit
    capital = p["capital"]
    result = {
        "payment": payment, "principal": principal, "refix_payment": refix, "ltv": ltv,
        "end_relief_payment": loan[end_relief]["payment"] if end_relief is not None else None,
        "interest": interests, "extra_interest": interests - base_interests,
        "upfront": upfront, "emergency": emergency, "stress_reserve": deficit,
        "required": required, "gap": None if capital is None else capital - required,
        "liquid_min": None if capital is None else capital - upfront - deficit,
        "negative_months": sum(row["flow"] < -0.005 for row in rows),
        "drawdown": drawdown, "worst": worst, "timeline": rows, "warnings": warnings,
        "daily": daily, "leave_start": leave_start.isoformat() if p["leave_active"] else None,
        "maternity_end": maternity_end.isoformat() if daily > 0 else None,
        "return_day": return_day.isoformat() if p["leave_active"] else None,
        "rent_gap": None if p["rent"] is None else payment + p["owner_cost"] - p["rent"],
    }
    forecast = dict(p, plan="work", leave_active=p["child"],
                    my_loss=p["my_loss"] and p["my_loss_length"] > 0, her_loss=False,
                    my_loss_dvz=my_unemployment_dvz(values, p["savings_start"]))
    forecast_warnings = []
    calendar_dates = maternity_calendar(forecast, forecast_warnings)
    savings, rental_rows = savings_projection(forecast, upfront, living, car, payment, calendar_dates)
    result["savings"] = savings
    if include_forecast:
        result["net_salaries"] = {key: p[key] for key in ("my_salary", "her_salary")}
        rows = forecast_timeline(forecast, savings, purchase_costs, base, calendar_dates, rental_rows)
        result["baseline_timeline"] = rows
        result["forecast_loss_month"] = (
            add_months(date.fromisoformat(p["savings_start"] + "-01"), p["my_loss_start"] - 1).isoformat()[:7]
            if forecast["my_loss"] else None
        )
        if forecast["my_loss"]:
            if values["my_loss_dvz"] is None and values.get("my_gross") is None:
                forecast_warnings.append("Для оценки пособия укажите свою зарплату брутто или дневной DVZ.")
            elif values["my_loss_dvz"] is None:
                forecast_warnings.append("Пособие оценено по стабильному брутто; право предполагается. "
                                         "Для дат после июня 2027 используется последний опубликованный в модели лимит DVZ.")
            elif not forecast["my_loss_dvz"]:
                forecast_warnings.append("Пособие по безработице не учтено: дневной DVZ равен нулю.")
        purchase_month = savings["purchase_month"]
        result["baseline_refix_month"] = (
            add_months(date.fromisoformat(purchase_month + "-01"), fixed).isoformat()[:7]
            if refix_stress and purchase_month and 0 < fixed < len(base) else None
        )
        if p["child"]:
            daily, leave_start, maternity_end, return_day, _ = calendar_dates
            result["forecast_maternity"] = {
                "daily": daily, "leave_start": leave_start.isoformat(),
                "maternity_end": maternity_end.isoformat() if daily else None,
                "return_day": return_day.isoformat(),
            }
        if any(row["month"] >= "2027-01" and row["income"]["parental"] for row in rows or []):
            forecast_warnings.append("Ставки rodičovský на 2027 взяты из проекта LP/2026/511; для следующих лет используются те же настройки.")
        result["forecast_warnings"] = forecast_warnings
    return result


def calculate_overrides(overrides):
    return calculate(validated_values(read_settings(), overrides))


ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/backend.js": ("backend.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
}


class DashboardHandler(BaseHTTPRequestHandler):
    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, payload, status=200):
        self.reply(status, "application/json", json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"))

    def localhost_request(self):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update({"127.0.0.1", "localhost"})
        origin = self.headers.get("Origin")
        return (
            self.headers.get("Host") in hosts
            and (origin is None or origin in {f"http://{host}" for host in hosts})
        )

    def do_GET(self):
        if not self.localhost_request():
            self.json({"error": "Откройте дашборд через localhost."}, 403)
        elif self.path == "/api/settings":
            self.json(read_settings())
        elif self.path in ASSETS:
            file, mime = ASSETS[self.path]
            self.reply(200, mime, (ROOT / file).read_bytes())
        else:
            self.json({"error": "Страница не найдена."}, 404)

    def do_POST(self):
        if not self.localhost_request():
            self.json({"error": "Откройте дашборд через localhost."}, 403)
            return
        if self.path != "/api/calculate" or self.headers.get_content_type() != "application/json":
            self.json({"error": "Неизвестный запрос."}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65_536:
                raise ValueError("Некорректный размер запроса.")
            overrides = json.loads(self.rfile.read(length))
            self.json(calculate_overrides(overrides))
        except (ValueError, UnicodeError) as error:
            self.json({"error": str(error)}, 400)

    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="порт локального сервера")
    parser.add_argument("--summary", action="store_true", help="показать результаты без браузера")
    args = parser.parse_args()
    try:
        values = validated_values(read_settings(), {})
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Ошибка settings.json: {error}\n")
    if args.summary:
        result = calculate(values, False)
        worst = result["timeline"][result["worst"]]
        print(json.dumps({
            "payment": round(result["payment"], 2),
            "refix_payment": None if result["refix_payment"] is None else round(result["refix_payment"], 2),
            "worst_month": worst["month"], "worst_flow": round(worst["flow"], 2),
            "drawdown": round(result["drawdown"], 2), "capital_required": round(result["required"], 2),
            "negative_months": result["negative_months"], "warnings": result["warnings"],
            "savings": result["savings"],
        }, ensure_ascii=sys.stdout.encoding != "utf-8", indent=2))
        return
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler) as server:
            print(f"Дашборд: http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return
    except OSError as error:
        parser.exit(1, f"Не удалось открыть локальный сервер: {error}\n")


if __name__ == "__main__":
    main()
