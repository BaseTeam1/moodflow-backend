"""Written summary of a report, from a template (no LLM yet).

BR2: only descriptive statements about the user's own entries, never a diagnosis or a clinical term.
Ukrainian, gender-neutral wording (the user's gender is unknown). Crisis entries are not singled out.
"""
from datetime import date

from app.schemas.analytics import PeriodSummary

GENERATOR = "template-v1"

# Smallest difference in average score / stress (1-5 scale) that the text calls out.
NOTABLE_DIFF = 0.5
GOOD_SLEEP_HOURS = 7
MIN_GROUP_ENTRIES = 2

DISCLAIMER = "Це опис твоїх записів, а не медичний висновок."

Row = tuple[date, int, int | None, float | None]  # day, score, stress_level, sleep_hours


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def num(value: float) -> str:
    """3.25 -> '3,3'; 7.0 -> '7'."""
    text = f"{value:.1f}".replace(".", ",")
    return text.removesuffix(",0")


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _halves(start: date, end: date, rows: list[Row], pick) -> tuple[float | None, float | None]:
    """Averages of `pick(row)` in the first and the second half of the period."""
    middle = start.toordinal() + ((end - start).days + 1) / 2
    first = [pick(r) for r in rows if r[0].toordinal() < middle and pick(r) is not None]
    second = [pick(r) for r in rows if r[0].toordinal() >= middle and pick(r) is not None]
    return _avg(first), _avg(second)


def _mood_level(avg: float) -> str:
    if avg >= 4:
        return "добрим"
    if avg >= 3:
        return "рівним"
    return "невисоким"


def _stress_level(avg: float) -> str:
    if avg >= 4:
        return "високим"
    if avg >= 2.5:
        return "помірним"
    return "низьким"


def build(start: date, end: date, rows: list[Row], summary: PeriodSummary) -> str:
    n, days = summary.entries_count, summary.days_with_entries
    lines = [
        (
            f"З {start:%d.%m.%Y} по {end:%d.%m.%Y} у щоденнику {n} {plural(n, 'запис', 'записи', 'записів')} "
            f"за {days} {plural(days, 'день', 'дні', 'днів')}."
        )
    ]

    lines.append(
        f"Настрій здебільшого був {_mood_level(summary.avg_score)}: у середньому {num(summary.avg_score)} з 5."
    )
    first, second = _halves(start, end, rows, lambda r: r[1])
    if first is not None and second is not None and abs(second - first) >= NOTABLE_DIFF:
        direction = "вищим" if second > first else "нижчим"
        lines.append(
            f"У другій половині періоду настрій був {direction}, ніж у першій ({num(second)} проти {num(first)})."
        )

    if summary.avg_stress_level is not None:
        lines.append(
            f"Рівень стресу в середньому був {_stress_level(summary.avg_stress_level)} "
            f"({num(summary.avg_stress_level)} з 5)."
        )
        first, second = _halves(start, end, rows, lambda r: r[2])
        if first is not None and second is not None and abs(second - first) >= NOTABLE_DIFF:
            lines.append(f"Ближче до кінця періоду стрес {'зростав' if second > first else 'знижувався'}.")

    if summary.avg_sleep_hours is not None:
        lines.append(f"Сон у середньому тривав {num(summary.avg_sleep_hours)} год.")
        rested = [r[1] for r in rows if r[3] is not None and r[3] >= GOOD_SLEEP_HOURS]
        short = [r[1] for r in rows if r[3] is not None and r[3] < GOOD_SLEEP_HOURS]
        if len(rested) >= MIN_GROUP_ENTRIES and len(short) >= MIN_GROUP_ENTRIES:
            a, b = _avg(rested), _avg(short)
            if abs(a - b) >= NOTABLE_DIFF:
                lines.append(
                    f"У дні, коли сон тривав {GOOD_SLEEP_HOURS} годин і більше, настрій був "
                    f"{'вищим' if a > b else 'нижчим'} ({num(a)} проти {num(b)})."
                )

    tags = [t for t in summary.top_tags if t.entries_count >= MIN_GROUP_ENTRIES]
    if len(tags) >= 2:
        best = max(tags, key=lambda t: t.avg_score)
        worst = min(tags, key=lambda t: t.avg_score)
        if best.avg_score - worst.avg_score >= NOTABLE_DIFF:
            lines.append(
                f"Найвищий середній настрій був у записах з тегом «{best.name}» ({num(best.avg_score)}), "
                f"найнижчий — з тегом «{worst.name}» ({num(worst.avg_score)})."
            )

    lines.append(DISCLAIMER)
    return " ".join(lines)
