"""iCalendar export (RFC 5545)."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines may be at most 75 bytes, without splitting a UTF-8 character."""
    parts, current = [], b""
    for char in line:
        encoded = char.encode()
        if len(current) + len(encoded) > 73:
            parts.append(current.decode())
            current = b""
        current += encoded
    return "\r\n ".join([*parts, current.decode()])


def to_ics(trip_id: str, plan: dict) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//TravelBrain//EN", "CALSCALE:GREGORIAN"]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    for day in plan["days"]:
        try:
            zone = ZoneInfo(plan["stops"][day["stop"] - 1]["timezone"])
        except ZoneInfoNotFoundError:
            zone = UTC
        for item in day["items"]:
            try:
                begins = datetime.strptime(f"{day['date']} {item['time']}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            begins = begins.replace(tzinfo=zone).astimezone(UTC)
            ends = begins + timedelta(minutes=max(item["duration_min"], 15))
            lines += [
                "BEGIN:VEVENT",
                f"UID:{trip_id}-{item['id']}@travelbrain",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{begins:%Y%m%dT%H%M%SZ}",
                f"DTEND:{ends:%Y%m%dT%H%M%SZ}",
                f"SUMMARY:{_escape(item['title'])}",
                f"DESCRIPTION:{_escape(item['detail'])}",
            ]
            if place := item["place"]:
                lines += [f"LOCATION:{_escape(place['name'])}", f"GEO:{place['lat']};{place['lon']}"]
            lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(map(_fold, lines)) + "\r\n"
