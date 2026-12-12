"""Pay formatting: stated pay only, never Adzuna estimates."""

import json

from radar.pay import format_pay


def test_jsearch_hourly_range():
    raw = json.dumps({"salary": [24.5, 33.8, "HOUR"]})
    assert format_pay("jsearch", raw) == "$24.50–$33.80/hr"


def test_jsearch_yearly_single():
    assert format_pay("jsearch", {"salary": [52000, 52000, "YEAR"]}) == "$52k/yr"


def test_adzuna_estimate_hidden_stated_shown():
    est = {"salary_min": 40000, "salary_max": 50000, "salary_predicted": "1"}
    stated = {"salary_min": 45000, "salary_max": 60000, "salary_predicted": "0"}
    legacy = {"salary_min": 45000, "salary_max": 60000}
    assert format_pay("adzuna", est) is None
    assert format_pay("adzuna", stated) == "$45k–$60k/yr"
    assert format_pay("adzuna", legacy) is None


def test_usajobs_rate_codes():
    raw = {"pay": [{"MinimumRange": "21.5", "MaximumRange": "28", "RateIntervalCode": "PH"}]}
    assert format_pay("usajobs", raw) == "$21.50–$28/hr"


def test_no_pay_cases():
    assert format_pay("workable", {"x": 1}) is None
    assert format_pay("jsearch", {"salary": [None, None, None]}) is None
    assert format_pay("jsearch", "not json") is None


def test_pay_sort_key_normalizes_to_hourly():
    from radar.pay import pay_sort_key

    assert pay_sort_key("$45k–$67k/yr") == "00021.63"
    assert pay_sort_key("$21.50–$28/hr") == "00021.50"
    assert pay_sort_key("$27.01–$31.05/hr") > pay_sort_key("$45k–$67k/yr")
    assert pay_sort_key(None) == ""
