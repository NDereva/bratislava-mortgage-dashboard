import json
import os
import subprocess
import sys
import unittest

import dashboard


class DashboardTests(unittest.TestCase):
    def test_rate_stress_changes_payment_only_after_fixation(self):
        values = self.forecast_values(
            savings_start="2027-01", capital=24000, price=100000, down_pct=10,
            closing=0, furnishing=0, emergency_months=6, term_years=30,
            rate_pct=0, fixed_months=12, refix_pct=6, refix_stress=False,
        )
        normal = dashboard.calculate(values)
        stress = dashboard.calculate(dict(values, refix_stress=True))
        normal_payments = [row["expenses"]["mortgage"] for row in normal["baseline_timeline"][:13]]
        stress_payments = [row["expenses"]["mortgage"] for row in stress["baseline_timeline"][:13]]
        self.assertEqual(normal_payments, [250] * 13)
        self.assertIsNone(normal["baseline_refix_month"])
        self.assertEqual(stress["baseline_refix_month"], "2028-01")
        self.assertEqual(stress_payments[:12], normal_payments[:12])
        self.assertGreater(stress_payments[12], 250)
        self.assertEqual(stress["savings"], normal["savings"])

    def forecast_values(self, **overrides):
        baseline = dict(
            rent=750, my_salary=2750, her_salary=0, investing="off", child=False, car=False,
            my_loss=False, tax_refund=0, groceries=0, transit=0, services=0, leisure=0,
            other_living=0, clothing=0, other_debt=0,
        )
        return dashboard.validated_values(dashboard.read_settings(), baseline | overrides)

    def test_rental_budget_uses_income_and_expenses_and_replaces_rent_at_purchase(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "savings_start": "2027-02", "capital": 31400, "price": 100000,
            "down_pct": 10, "closing": 0, "furnishing": 0, "emergency_months": 0,
            "term_years": 30, "fixed_months": 360, "rate_pct": 0, "owner_cost": 100,
            "rent": 750, "my_salary": 2000, "her_salary": 500, "groceries": 650,
            "transit": 0, "services": 0, "leisure": 0, "other_living": 0, "clothing": 0,
            "other_debt": 0, "investing": "off", "car": True, "car_upfront": 22500,
            "car_running": 200, "child": False, "my_loss": False, "tax_refund": 0,
            "annual_medical": 0, "annual_vacation": 0,
        })
        result = dashboard.calculate(values)
        rent, purchase = result["baseline_timeline"][:2]
        self.assertEqual((rent["housing"], rent["flow"]), ("rent", 1100))
        self.assertEqual((rent["total_in"], rent["total_out"]), (2500, 1400))
        self.assertEqual((purchase["housing"], purchase["expenses"]["mortgage"]), ("purchase", 250))
        self.assertEqual(purchase["expenses"]["car_running"], 200)
        self.assertEqual(purchase["purchase_costs"]["car_upfront"], 22500)
        self.assertEqual(purchase["flow"] + 32500, 1300)

    def test_other_debt_ends_on_calendar_in_both_budgets(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "savings_start": "2027-02", "capital": 7200, "rent": 0,
            "my_salary": 1000, "her_salary": 0, "investing": "off", "tax_refund": 0,
            "price": 10000, "down_pct": 100, "closing": 0, "furnishing": 0, "owner_cost": 0,
            "groceries": 0, "transit": 0, "services": 0, "leisure": 0, "other_living": 0,
            "clothing": 0, "other_debt": 100, "other_debt_months": 2, "emergency_months": 2,
            "child": False, "my_loss": False, "car": False, "annual_medical": 0, "annual_vacation": 0,
        })
        late = dashboard.calculate(values)
        self.assertEqual(late["savings"]["purchase_month"], "2027-05")
        self.assertEqual(late["savings"]["reserve"], 0)
        self.assertEqual([row["flow"] for row in late["baseline_timeline"][:3]], [900, 900, 1000])

        early = dashboard.calculate(dict(values, capital=10100, my_salary=100))
        self.assertEqual(early["savings"]["purchase_month"], "2027-03")
        self.assertEqual(early["savings"]["reserve"], 100)
        self.assertEqual([row["expenses"]["other_debt"] for row in early["baseline_timeline"][1:3]], [100, 0])

        indefinite = dashboard.calculate(dict(values, capital=10200, other_debt_months=None))
        self.assertEqual(indefinite["savings"]["reserve"], 200)
        self.assertEqual(indefinite["baseline_timeline"][2]["expenses"]["other_debt"], 100)

    def test_clothing_counts_in_both_budgets_and_in_reserve(self):
        values = self.forecast_values(
            savings_start="2027-02", capital=0, emergency_months=6,
            annual_medical=0, annual_vacation=0, clothing=80,
        )
        result = dashboard.calculate(values)
        baseline = dashboard.calculate(dict(values, clothing=0))
        self.assertAlmostEqual(result["savings"]["target"] - baseline["savings"]["target"], 480)
        self.assertEqual(result["baseline_timeline"][0]["flow"], 1920)
        owner = next(row for row in result["baseline_timeline"] if row["housing"] == "owner")
        base_owner = next(row for row in baseline["baseline_timeline"] if row["housing"] == "owner")
        self.assertAlmostEqual(base_owner["flow"] - owner["flow"], 80)

    def test_annual_expenses_delay_purchase_and_repeat_afterwards(self):
        values = self.forecast_values(**{
            "savings_start": "2027-08", "horizon": 16, "capital": 9000,
            "annual_medical": 1000, "annual_vacation": 3000,
            "price": 100000, "down_pct": 10,
            "closing": 0, "furnishing": 0, "emergency_months": 0,
            "child": False, "my_loss": False, "car": False,
        })
        result = dashboard.calculate(values)
        self.assertEqual(result["savings"]["target"], 10000)
        self.assertEqual(result["savings"]["purchase_month"], "2027-10")
        rows = {row["month"]: row for row in result["baseline_timeline"]}
        self.assertEqual(rows["2027-08"]["flow"], -1000)
        self.assertEqual(rows["2027-09"]["cumulative"], 10000)
        self.assertEqual(rows["2028-01"]["expenses"]["annual_medical"], 1000)
        self.assertEqual(rows["2028-08"]["expenses"]["annual_vacation"], 3000)
        self.assertAlmostEqual(rows["2028-07"]["flow"] - rows["2028-08"]["flow"], 3000)

    def test_annual_expense_is_deducted_once_in_purchase_month(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "savings_start": "2027-01", "capital": 20000, "price": 100000,
            "down_pct": 10, "closing": 0, "furnishing": 0, "emergency_months": 0,
            "child": False, "my_loss": False, "car": False, "annual_medical": 1000,
        })
        january = dashboard.calculate(values)["baseline_timeline"][0]
        self.assertEqual(january["housing"], "purchase")
        self.assertEqual(january["expenses"]["annual_medical"], 1000)
        self.assertEqual(january["cash_after_purchase"], 10000)
        without_medical = dashboard.calculate(dict(values, annual_medical=0))["baseline_timeline"][0]
        self.assertAlmostEqual(without_medical["cumulative"] - january["cumulative"], 1000)

    def test_gross_salary_drives_net_and_benefit_unless_overridden(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "my_gross": 3000, "my_salary": None, "her_gross": 3500, "her_salary": None,
            "savings_start": "2027-01", "my_loss_start": 2, "my_loss_length": 1,
            "my_loss": True, "child": False, "investing": "off", "tax_bonus": 0,
            "capital": 0, "rent": 750, "my_loss_dvz": None,
        })
        result = dashboard.calculate(values)
        self.assertEqual(result["net_salaries"], {"my_salary": 2156.94, "her_salary": 2483.29})
        feb = result["baseline_timeline"][1]["income"]
        self.assertEqual(feb["my_salary"], 0)
        self.assertEqual(feb["my_unemployment"], 1380.9)
        self.assertEqual(result["baseline_timeline"][2]["income"]["my_unemployment"], 0)

        overridden = dashboard.calculate(dict(values, my_salary=2200, my_loss_dvz=50))
        self.assertEqual(overridden["net_salaries"]["my_salary"], 2200)
        self.assertEqual(overridden["baseline_timeline"][1]["income"]["my_unemployment"], 700)
        capped = dashboard.calculate(dict(values, my_gross=5000, my_salary=2200))
        self.assertEqual(capped["baseline_timeline"][1]["income"]["my_unemployment"], 1491.3)

    def test_my_job_loss_continues_across_purchase_and_salary_resumes(self):
        values = self.forecast_values(**{
            "annual_medical": 0, "annual_vacation": 0,
            "savings_start": "2027-01", "horizon": 12, "child": False, "car": False,
            "capital": 8000, "rent": 1000, "my_salary": 2000,
            "price": 100000, "down_pct": 10, "closing": 0, "furnishing": 0,
            "emergency_months": 0, "tax_bonus": 0, "investing": "off", "my_loss": True,
            "my_loss_start": 2, "my_loss_length": 8, "my_loss_dvz": 100,
        })
        result = dashboard.calculate(values)
        self.assertEqual(dashboard.calculate(dict(values, my_loss=False))["savings"]["purchase_month"], "2027-03")
        self.assertEqual(result["savings"]["purchase_month"], "2027-05")
        self.assertEqual(result["forecast_loss_month"], "2027-02")
        rows = result["baseline_timeline"]
        self.assertEqual([row["income"]["my_unemployment"] for row in rows[1:4]], [1400, 1550, 1500])
        self.assertEqual([row["income"]["my_unemployment"] for row in rows[4:9]], [1240, 900, 620, 0, 0])
        self.assertEqual([row["income"]["my_salary"] for row in rows[4:10]], [0, 0, 0, 0, 0, 2000])
        self.assertEqual(dashboard.calculate(dict(values, my_loss_dvz=0))
                         ["baseline_timeline"][1]["income"]["my_unemployment"], 0)

    def test_child_scenario_delays_purchase_and_does_not_restart_leave(self):
        values = self.forecast_values(**{
            "annual_medical": 0, "annual_vacation": 0,
            "savings_start": "2027-01", "horizon": 12, "child": True, "plan": "work",
            "birth": "2027-02-01", "lead_days": 0, "return_months": 3,
            "maternity_weeks": 4, "maternity_eligible": True, "maternity_manual": 1500,
            "parental_eligible": False, "tax_bonus": 0, "birth_grant": 0,
            "child_cost": 200, "child_upfront": 300, "child_allowance": 60,
            "capital": 6600, "groceries": 1050, "my_salary": 2000, "her_salary": 2000,
            "investing": "off", "car": False, "price": 100000, "down_pct": 10,
            "closing": 0, "furnishing": 0, "emergency_months": 0,
        })
        result = dashboard.calculate(values)
        reference = dashboard.calculate(dict(values, child=False))
        self.assertEqual(reference["savings"]["purchase_month"], "2027-03")
        self.assertEqual(result["savings"]["purchase_month"], "2027-04")
        jan, feb, mar, apr, may = result["baseline_timeline"][:5]
        self.assertEqual((jan["flow"], feb["flow"], mar["flow"]), (2200, 1160, 60))
        self.assertEqual(feb["income"]["maternity"], 1400)
        self.assertEqual(feb["expenses"]["child_upfront"], 300)
        self.assertEqual((apr["housing"], apr["income"]["her_salary"], apr["income"]["maternity"]),
                         ("purchase", 0, 0))
        self.assertEqual(may["income"]["her_salary"], 2000)
        self.assertEqual(result["forecast_maternity"]["return_day"], "2027-05-01")

        after_purchase = dashboard.calculate(dict(values, birth="2027-04-01"))
        self.assertEqual(after_purchase["savings"]["purchase_month"], "2027-03")
        self.assertEqual(after_purchase["baseline_timeline"][2]["income"]["her_salary"], 2000)
        self.assertEqual(after_purchase["baseline_timeline"][3]["income"]["maternity"], 1400)
        self.assertEqual(after_purchase["baseline_timeline"][3]["expenses"]["child_upfront"], 300)
        self.assertEqual(after_purchase["baseline_timeline"][6]["income"]["her_salary"], 2000)

        same_month = dashboard.calculate(dict(values, birth="2027-02-25"))
        self.assertEqual(same_month["forecast_maternity"], result["forecast_maternity"])
        self.assertEqual(same_month["baseline_timeline"], result["baseline_timeline"])

    def test_baseline_refix_uses_purchase_month_and_marks_first_new_payment(self):
        values = self.forecast_values(**{
            "annual_medical": 0, "annual_vacation": 0,
            "savings_start": "2027-01", "first_month": "2027-12", "horizon": 84, "child": False,
            "price": 100000, "down_pct": 10, "closing": 0, "furnishing": 0,
            "term_years": 30, "rate_pct": 0, "refix_pct": 6, "refix_stress": True, "emergency_months": 0,
            "capital": 8000, "car": False,
        })
        for fixed, expected in ((12, "2028-02"), (36, "2030-02"), (60, "2032-02"), (120, "2037-02")):
            with self.subTest(fixed=fixed):
                result = dashboard.calculate(dict(values, fixed_months=fixed))
                self.assertEqual(result["baseline_refix_month"], expected)
                rows = result["baseline_timeline"]
                if fixed < 84:
                    self.assertEqual(rows[fixed + 1]["month"], expected)
                    self.assertEqual(rows[fixed]["expenses"]["mortgage"], 250)
                    self.assertGreater(rows[fixed + 1]["expenses"]["mortgage"], 250)
                else:
                    self.assertNotIn(expected, [row["month"] for row in rows])
        for overrides in ({"fixed_months": 0}, {"fixed_months": 360}, {"down_pct": 100, "capital": 100000},
                          {"my_salary": 750}):
            with self.subTest(overrides=overrides):
                result = dashboard.calculate(dict(values, **overrides))
                self.assertIsNone(result["baseline_refix_month"])

    def test_baseline_budget_switches_from_rent_to_ownership_and_keeps_reserve(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "annual_medical": 0, "annual_vacation": 0,
            "savings_start": "2027-01", "first_month": "2027-12", "horizon": 2, "child": False,
            "price": 100000, "down_pct": 10, "closing": 3000, "furnishing": 2000,
            "term_years": 30, "fixed_months": 360, "rate_pct": 0, "owner_cost": 100,
            "groceries": 650, "transit": 0, "services": 0, "leisure": 0, "other_living": 0, "other_debt": 0,
            "clothing": 0, "car": False, "investing": "off", "emergency_months": 6,
            "capital": 19900, "rent": 750, "my_loss": False,
            "my_salary": 2000, "her_salary": 500, "plan": "no_work", "tax_refund": 0,
        })
        result = dashboard.calculate(values)
        rent, purchase, owner = result["baseline_timeline"]
        self.assertEqual((rent["month"], rent["housing"], rent["flow"], rent["cumulative"]),
                         ("2027-01", "rent", 1100, 21000))
        self.assertEqual((purchase["month"], purchase["housing"]), ("2027-02", "purchase"))
        self.assertEqual(purchase["purchase_costs"], {"down_payment": 10000, "closing": 3000, "furnishing": 2000})
        self.assertEqual(purchase["cash_after_purchase"], 6000)
        self.assertEqual(purchase["expenses"]["mortgage"], 250)
        self.assertEqual(purchase["income"]["her_salary"], 500)
        self.assertEqual((purchase["flow"], purchase["cumulative"]), (-13500, 7500))
        self.assertEqual((owner["month"], owner["housing"], owner["flow"], owner["cumulative"]),
                         ("2027-03", "owner", 1500, 9000))
        self.assertEqual(result["timeline"][0]["month"], "2027-12")
        self.assertEqual(result["timeline"][0]["income"]["her_salary"], 0)

        ready = dashboard.calculate(dict(values, capital=21000))["baseline_timeline"]
        self.assertEqual((ready[0]["month"], ready[0]["housing"]), ("2027-01", "purchase"))
        waiting = dashboard.calculate(dict(values, my_salary=900))["baseline_timeline"]
        self.assertEqual([row["housing"] for row in waiting], ["rent", "rent"])
        self.assertEqual([row["cumulative"] for row in waiting], [19900, 19900])
        self.assertIsNone(dashboard.calculate(dict(values, capital=None))["baseline_timeline"])

    def test_savings_reaches_goal_at_month_end_with_purchase_next_month(self):
        values = dashboard.validated_values(dashboard.read_settings(), {
            "annual_medical": 0, "annual_vacation": 0,
            "first_month": "2027-01", "savings_start": "2026-12", "child": False,
            "price": 100000, "down_pct": 10, "closing": 0, "furnishing": 0,
            "emergency_months": 0, "capital": 7500, "rent": 500, "car": False,
            "my_salary": 2000, "her_salary": 500, "investing": "always",
            "pension": 70, "etf": 30, "plan": "no_work", "my_loss": True,
            "groceries": 650, "transit": 0, "services": 0, "leisure": 0,
            "other_living": 0, "clothing": 0, "other_debt": 0, "horizon": 12,
        })
        savings = dashboard.calculate(values, False)["savings"]
        self.assertEqual(savings["target"], 10000)
        self.assertEqual(savings["months"], 2)
        self.assertEqual(savings["purchase_month"], "2027-02")

        funded = dashboard.calculate(dict(values, capital=10000, rent=None), False)["savings"]
        self.assertEqual(funded["months"], 0)
        self.assertEqual(funded["purchase_month"], "2026-12")
        higher_expenses = dashboard.calculate(dict(values, groceries=950), False)
        self.assertEqual(higher_expenses["savings"]["target"], savings["target"])
        self.assertEqual(higher_expenses["savings"]["purchase_month"], "2027-03")
        self.assertEqual(higher_expenses["timeline"][0]["expenses"]["living"], 950)

        with_reserve = dashboard.calculate(dict(
            values, term_years=30, fixed_months=360, rate_pct=0,
            owner_cost=100, emergency_months=6,
        ), False)["savings"]
        self.assertEqual(with_reserve["reserve_monthly"], 1000)
        self.assertEqual(with_reserve["reserve"], 6000)
        self.assertEqual(with_reserve["target"], 16000)

    def test_savings_reports_missing_inputs_and_unreachable_goal(self):
        values = self.forecast_values(capital=0, horizon=1)
        for overrides, expected in (
            ({"capital": None}, "missing_inputs"),
            ({"rent": None}, "missing_rent"),
            ({"my_salary": 750}, "no_surplus"),
            ({"price": 100000000, "down_pct": 100}, "beyond_horizon"),
        ):
            with self.subTest(expected=expected, overrides=overrides):
                savings = dashboard.calculate(dict(values, **overrides), False)["savings"]
                self.assertEqual(savings["status"], expected)
                self.assertIsNone(savings["purchase_month"])

    def test_shortened_relief_warns_without_changing_payoff(self):
        settings = dashboard.read_settings()
        values = dashboard.validated_values(settings, {
            "child": False, "term_years": 1, "relief": "interest",
            "relief_start": 10, "relief_months": 3,
        })
        result = dashboard.calculate(values, False)
        self.assertEqual(sum(row["relief"] for row in result["timeline"]), 2)
        self.assertEqual(result["timeline"][11]["debt"], 0)
        self.assertTrue(result["warnings"], "Expected a warning about shortened relief")
        full = dashboard.calculate(dict(values, relief_months=2), False)
        self.assertEqual(full["warnings"], [])

    def test_summary_is_readable_json_with_legacy_stdout(self):
        command = (
            "import dashboard; from unittest.mock import patch; "
            "settings = dashboard.read_settings(); "
            "fields = dashboard.configured_fields(settings); "
            "fields['relief']['value'] = 'interest'; "
            "fields['relief_months']['value'] = 0; "
            "with_settings = patch.object(dashboard, 'read_settings', return_value=settings); "
            "with_settings.start(); dashboard.main()"
        )
        process = subprocess.run(
            [sys.executable, "-B", "-c", command, "--summary"], cwd=dashboard.ROOT,
            env=dict(os.environ, PYTHONIOENCODING="cp1252:strict"),
            capture_output=True, encoding="cp1252", check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        summary = json.loads(process.stdout)
        self.assertTrue(any("Послабление" in warning for warning in summary["warnings"]))
