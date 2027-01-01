import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple


def parse_time(value: str) -> datetime:
    """Parse an API timestamp without assuming the machine timezone.

    Args:
        value: ISO 8601 timestamp with an explicit UTC offset.

    Returns:
        The equivalent UTC datetime.

    Raises:
        ValueError: The timestamp is missing, malformed, or lacks a timezone.
    """
    if not isinstance(value, str):
        raise ValueError("Expected an ISO timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


class ResetTime(NamedTuple):
    """One time and its context, shared by the card and text fallback."""

    label: str
    time: str
    date: str = ""
    note: str = ""
    is_watch: bool = False


@dataclass
class Forecast:
    """A public forecast snapshot, separate from any personal quota."""

    updated_at: datetime
    last_reset: datetime | None
    payload: dict[str, Any]

    @classmethod
    def from_payload(cls, payload: dict) -> "Forecast":
        """Validate timestamps and probabilities before changing state.

        Args:
            payload: JSON returned by the public forecast API.

        Returns:
            A snapshot for queries and reset comparison.

        Raises:
            ValueError: Required fields are absent or have invalid values.
        """
        if not isinstance(payload, dict) or "last_reset_at" not in payload:
            raise ValueError("Missing forecast fields")
        updated = parse_time(payload.get("updated_at"))
        last = payload["last_reset_at"]
        last = parse_time(last) if last is not None else None
        if last and last > updated:
            raise ValueError("Last reset is later than the snapshot")
        probabilities = payload.get("probabilities")
        if not isinstance(probabilities, dict):
            raise ValueError("Missing probabilities")
        for key in ("rounded_24h", "rounded_48h"):
            value = probabilities.get(key)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= 100
            ):
                raise ValueError("Invalid probability")
        for key in ("latest_alert", "official_signal", "time_window", "cadence"):
            if payload.get(key) is not None and not isinstance(payload[key], dict):
                raise ValueError(f"Invalid {key}")
        return cls(updated, last, payload)

    def is_fresh(self) -> bool:
        """Check whether the source can be used for live notifications.

        Returns:
            True for snapshots no more than 30 minutes old or 5 minutes ahead.
        """
        age = (datetime.now(timezone.utc) - self.updated_at).total_seconds()
        return -300 <= age <= 1800 and not self.payload.get("stale", False)

    def watch_deadline(self, alert: dict) -> datetime | None:
        """Read the same window boundary for expiration, messages and queries.

        Args:
            alert: The site's latest Watch.

        Returns:
            The end of the announced window, if available.

        Raises:
            ValueError: The supplied window or timestamp is malformed.
        """
        window = alert.get("window")
        signal = self.payload.get("official_signal") or {}
        if not window and (
            (alert.get("id") and alert["id"] == signal.get("tweet_id"))
            or (alert.get("source_at") and alert["source_at"] == signal.get("at"))
            or (alert.get("url") and alert["url"] == signal.get("url"))
        ):
            window = signal.get("window")
        if window is None:
            return None
        if not isinstance(window, dict):
            raise ValueError("Invalid Watch window")
        deadline = window.get("end_at") or window.get("target_at")
        return parse_time(deadline) if deadline else None

    def active_watch(self) -> tuple[str, dict[str, Any]] | None:
        """Select a live reset promise without treating it as a completed reset.

        Returns:
            The upstream event ID and Watch details, or None for inactive,
            malformed, expired, or already fulfilled signals.
        """
        alert_id = self.payload.get("alert_event_id")
        alert = self.payload.get("latest_alert")
        if (
            not isinstance(alert_id, str)
            or not alert_id.strip()
            or not isinstance(alert, dict)
            or alert.get("kind") != "watch"
            or alert.get("state") != "active"
        ):
            return None
        score = alert.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or score not in (83, 93)
        ):
            return None
        try:
            source_at = parse_time(alert.get("source_at"))
            if source_at > self.updated_at or (
                self.last_reset and source_at <= self.last_reset
            ):
                return None
            deadline = self.watch_deadline(alert)
            if deadline and deadline <= datetime.now(timezone.utc):
                return None
        except ValueError:
            return None
        return alert_id, alert

    def render_notification(self, tz: timezone, *, watch: dict | None = None) -> str:
        """Summarize a pending promise or confirmed public reset for group delivery.

        Args:
            tz: Fixed display timezone from the plugin configuration.
            watch: Validated active Watch, omitted for a confirmed reset.

        Returns:
            A plain-text alert with local timing and links for group chats.

        Raises:
            ValueError: A reset confirmation has no recorded reset time.
        """
        zone = "北京时间" if tz == timezone(timedelta(hours=8)) else tz.tzname(None)
        if watch is not None:
            timing = "具体时间待公布"
            deadline = self.watch_deadline(watch)
            if deadline:
                local = deadline.astimezone(tz)
                # Round up so the displayed deadline never precedes the window end.
                if local.second or local.microsecond:
                    local += timedelta(minutes=1)
                timing = f"预计 {local.month} 月 {local.day} 日 {local:%H:%M} 前完成（{zone}）"
            lines = [
                "⏳ Codex 额度重置预告",
                "",
                "Tibo 已发推预告新一轮额度重置。",
                f"🕒 {timing}",
                f"📊 预告信号评分 {watch['score']:g}%",
                "",
                "重置完成后将再次通知。",
            ]
            url = watch.get("url")
            if (
                isinstance(url, str)
                and url.startswith(("https://x.com/", "https://twitter.com/"))
                and not any(char.isspace() for char in url)
            ):
                lines.append(f"🔗 原推 {url}")
        else:
            if self.last_reset is None:
                raise ValueError("Missing confirmed reset time")
            local = self.last_reset.astimezone(tz)
            lines = [
                "🎉 Codex 额度已重置！",
                "",
                f"🕒 {local.month} 月 {local.day} 日 {local:%H:%M}（{zone}）",
                "",
                "本轮全局额度重置已确认，快去看看你的额度吧！",
                "",
            ]
        lines.append("🔗 数据来源 https://codex-reset.com/")
        return "\n".join(lines)

    def historical_estimate(self) -> datetime | None:
        """Apply the site's recent median interval to the last public reset.

        Returns:
            The historical estimate in UTC, or None without usable history.
        """
        median = (self.payload.get("cadence") or {}).get("recent_median_days")
        if (
            self.last_reset
            and isinstance(median, (int, float))
            and not isinstance(median, bool)
            and 0 < median <= 365
        ):
            return self.last_reset + timedelta(days=median)
        return None

    def status_times(self, tz: timezone) -> tuple[ResetTime, ResetTime]:
        """Select the confirmed time and the best available future indication.

        Args:
            tz: Display timezone configured for the plugin.

        Returns:
            Localized columns for the last reset and the next announcement or
            estimate. An undated promise takes precedence over historical data.
        """
        now = datetime.now(tz)
        last = ResetTime("上次重置", "暂无记录")
        if self.last_reset:
            local = self.last_reset.astimezone(tz)
            minutes = int((now - local).total_seconds() // 60)
            if minutes >= 1440:
                elapsed = f"{minutes // 1440} 天前"
            elif minutes >= 60:
                elapsed = f"{minutes // 60} 小时前"
            elif minutes >= 1:
                elapsed = f"{minutes} 分钟前"
            else:
                elapsed = "刚刚"
            date = (
                f"{local.month} 月 {local.day} 日"
                if local.year == now.year
                else f"{local:%Y-%m-%d}"
            )
            last = ResetTime("上次重置", f"{local:%H:%M}", date, elapsed)

        watch = self.active_watch()
        if watch:
            upcoming = self.watch_deadline(watch[1])
            if not upcoming:
                return last, ResetTime(
                    "Tibo 预告", "时间待定", note="尚未确认重置", is_watch=True
                )
            if upcoming.second or upcoming.microsecond:
                upcoming += timedelta(minutes=1)
            label, note = "Tibo 预告", "待确认"
        else:
            upcoming = self.historical_estimate()
            if not upcoming or upcoming <= now:
                return last, ResetTime("下次重置", "时间待定", note="暂无有效预告")
            label, note = "历史推算", "仅供参考"
        local = upcoming.astimezone(tz)
        date = (
            f"{local.month} 月 {local.day} 日"
            if local.year == now.year
            else f"{local:%Y-%m-%d}"
        )
        time = f"{local:%H:%M} 前" if watch else f"{local:%H:%M}"
        return last, ResetTime(label, time, date, note, is_watch=watch is not None)

    def render(self, tz: timezone, action: str = "status") -> str:
        """Render a compact text alternative or a detailed query.

        Args:
            tz: Display timezone selected in plugin configuration.
            action: One of status, last, or forecast.

        Returns:
            A Chinese response with a link to the source.
        """
        if action == "status":
            zone = "北京时间" if tz == timezone(timedelta(hours=8)) else tz.tzname(None)
            lines = [f"Codex 额度重置（{zone}）"]
            for item in self.status_times(tz):
                value = f"{item.date} {item.time}".strip()
                note = f" · {item.note}" if item.note else ""
                lines.append(f"{item.label}  {value}{note}")
            lines.append("查看详情 https://codex-reset.com/")
            return "\n".join(lines)

        data = self.payload
        lines = ["Codex 公共重置信息"]
        if action != "forecast":
            if self.last_reset:
                local = self.last_reset.astimezone(tz)
                elapsed = max(
                    0,
                    int((datetime.now(timezone.utc) - self.last_reset).total_seconds()),
                )
                days, hours = divmod(elapsed // 3600, 24)
                lines.extend(
                    [
                        f"上次重置：{local:%Y-%m-%d %H:%M:%S %Z}",
                        f"距今：{days} 天 {hours} 小时（网站记录的公告/确认时间）",
                    ]
                )
            else:
                lines.append("上次重置：网站暂无记录。")
            alert = data.get("latest_alert") or {}
            if alert.get("kind") == "reset" and alert.get("state") == "confirmed":
                try:
                    matches = parse_time(alert.get("source_at")) == self.last_reset
                except ValueError:
                    matches = False
                if matches and isinstance(alert.get("url"), str):
                    lines.append(f"公告：{alert['url']}")
        if action != "last":
            signal = data.get("official_signal") or {}
            watch = self.active_watch()
            if watch:
                _, alert = watch
                lines.append("当前状态：Tibo 已预告重置，等待确认。")
                lines.append(
                    f"网站预告信号评分：{alert['score']:g}%（不是 24 小时概率）"
                )
                summary = alert.get("summary")
                if isinstance(summary, str) and summary.strip():
                    lines.append(f"预告原文：{summary.strip()}")
                source_at = parse_time(alert["source_at"]).astimezone(tz)
                lines.append(f"预告发布：{source_at:%Y-%m-%d %H:%M:%S %Z}")
                url = alert.get("url")
                if isinstance(url, str) and url.startswith("https://"):
                    lines.append(f"推文：{url}")
                target_at = self.watch_deadline(alert)
            else:
                window = signal.get("window") or signal
                target = (
                    (window.get("target_at") or window.get("end_at"))
                    if isinstance(window, dict)
                    else None
                )
                try:
                    target_at = parse_time(target) if target else None
                except ValueError:
                    target_at = None
            probabilities = data["probabilities"]
            for hours in (24, 48):
                value = probabilities.get(f"rounded_{hours}h")
                display = f"{value:g}%" if value is not None else "暂无数据"
                prefix = "历史模型：" if watch else ""
                lines.append(
                    f"{prefix}网站计算时点起 {hours} 小时内重置概率：{display}"
                )
            confidence = {"low": "低", "medium": "中", "high": "高"}.get(
                data.get("confidence"), "未知"
            )
            lines.append(f"历史模型预测置信度：{confidence}")
            if target_at:
                lines.append(
                    f"公告窗口截止：{target_at.astimezone(tz):%Y-%m-%d %H:%M:%S %Z}"
                )
                lines.append("这是公告窗口边界，具体到账时间可能不同。")
                if target_at < datetime.now(timezone.utc):
                    lines.append("该窗口已经过去，尚不能据此认定已重置。")
            else:
                lines.append("下次确切时间：暂无可用的公告时间窗口。")
            estimate = self.historical_estimate()
            if estimate:
                median = data["cadence"]["recent_median_days"]
                lines.append(
                    f"按近期中位间隔 {median:g} 天推算：{estimate.astimezone(tz):%Y-%m-%d %H:%M %Z}"
                )
                lines.append("此时间由插件按历史间隔推算，仅作参考。")
                if estimate < datetime.now(timezone.utc):
                    lines.append("历史推算时间已过，不代表即将重置。")
            peak = data.get("time_window") or {}
            start, end = peak.get("start_hour"), peak.get("end_hour")
            if peak.get("timezone") == "UTC" and all(
                isinstance(h, int) and not isinstance(h, bool) and 0 <= h <= 23
                for h in (start, end)
            ):
                anchor = datetime(2000, 1, 1, tzinfo=timezone.utc)
                start_at = (anchor + timedelta(hours=start)).astimezone(tz)
                end_at = (
                    anchor + timedelta(hours=end if end > start else end + 24)
                ).astimezone(tz)
                across = "次日 " if end_at.date() > start_at.date() else ""
                lines.append(
                    f"历史常见时段：{start_at:%H:%M}–{across}{end_at:%H:%M %Z}"
                )
            lines.append(
                "网站预测与信号评分不保证重置时间；个人额度请以 Codex 中显示为准。"
            )
        lines.append(f"网站更新：{self.updated_at.astimezone(tz):%Y-%m-%d %H:%M:%S %Z}")
        lines.append("来源：https://codex-reset.com/")
        return "\n".join(lines)
