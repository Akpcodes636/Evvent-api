from html import escape
from urllib.parse import quote

import httpx

from core.config import settings
from logger import logger

import base64
import re
import smtplib

from email.message import EmailMessage
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

# ---------------------------------------------------------------------------
# Design tokens (Apple-inspired layout, Evvent brand colours)
# ---------------------------------------------------------------------------

FONT = "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Helvetica Neue', Helvetica, Arial, sans-serif"
MONO = "'SF Mono', SFMono-Regular, Menlo, Consolas, monospace"

# Evvent brand palette
NAV = "#126a97"         # nav bar, footer, brand hover
SURFACE = "#efecd9"     # site body / page background
BRAND = "#1c8cc8"       # buttons, links, accents
BRAND_HOVER = "#126a97" # button hover
BRAND_SOFT = "#e3f1f9"  # soft panels and icon backgrounds
INK = "#10324a"         # text on light backgrounds
WHITE = "#ffffff"       # text on dark backgrounds

# Supporting tints derived from INK so secondary text stays on-brand
GREY = "#3f5b70"        # secondary text
LIGHT = "#6b8294"       # labels, small print
LINE = "#d9e5ec"        # hairline dividers

# Aliases used by the building blocks below
CANVAS = BRAND_SOFT     # soft panels
BLUE = BRAND            # links
GREEN = BRAND           # "Free" total uses the brand colour

SUPPORT_EMAIL = "myevvnt.info@gmail.com"


def _e(value) -> str:
    """Escape user-supplied values before they go into HTML."""
    return escape(str(value), quote=True)


# ---------------------------------------------------------------------------
# Shared layout
# ---------------------------------------------------------------------------

def _wrap(body_html: str, preheader: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="color-scheme" content="light" />
  <meta name="supported-color-schemes" content="light" />
  <title>Evvent</title>
  <style>
    body {{ margin:0; padding:0; -webkit-text-size-adjust:100%; -ms-text-size-adjust:100%; }}
    table {{ border-collapse:collapse; }}
    a {{ color:{BRAND}; text-decoration:none; }}
    .btn {{ background-color:{BRAND} !important; }}
    .btn:hover {{ background-color:{BRAND_HOVER} !important; }}
    @media only screen and (max-width:600px) {{
      .outer {{ padding:0 !important; }}
      .nav, .foot, .card {{ border-radius:0 !important; }}
      .nav {{ padding:20px 24px !important; }}
      .inner {{ padding:40px 24px !important; }}
      .foot {{ padding:28px 24px !important; }}
      .h1 {{ font-size:28px !important; line-height:34px !important; }}
      .ref {{ font-size:22px !important; letter-spacing:2px !important; }}
    }}
  </style>
</head>
<body style="margin:0;padding:0;background-color:{SURFACE};">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;">{_e(preheader)}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:{SURFACE};">
    <tr>
      <td class="outer" align="center" style="padding:40px 16px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;">
          <tr>
            <td class="nav" style="background-color:{NAV};border-radius:18px 18px 0 0;padding:22px 48px;font-family:{FONT};">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td style="font-family:{FONT};font-size:22px;font-weight:700;letter-spacing:-0.4px;color:{WHITE};">Evvent</td>
                  <td align="right" style="font-family:{FONT};font-size:12px;color:{BRAND_SOFT};">Discover experiences</td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td class="card" style="background-color:{WHITE};">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td class="inner" style="padding:52px 48px;font-family:{FONT};color:{INK};">
                    {body_html}
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td class="foot" align="center" style="background-color:{NAV};border-radius:0 0 18px 18px;padding:32px 48px;font-family:{FONT};font-size:12px;line-height:19px;color:{WHITE};">
              Need help? Contact us at <a href="mailto:{SUPPORT_EMAIL}" style="color:{WHITE};text-decoration:underline;">{SUPPORT_EMAIL}</a><br />
              <span style="color:{BRAND_SOFT};">You received this email because you have an account or booking with Evvent.</span><br /><br />
              Copyright &copy; 2026 Evvent. All rights reserved.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

def _heading(text_html: str) -> str:
    return (
        f'<h1 class="h1" style="margin:0 0 12px;font-family:{FONT};font-size:34px;line-height:40px;'
        f'font-weight:600;letter-spacing:-0.6px;color:{INK};text-align:center;">{text_html}</h1>'
    )


def _lead(text_html: str) -> str:
    return (
        f'<p style="margin:0 0 36px;font-family:{FONT};font-size:17px;line-height:26px;'
        f'color:{GREY};text-align:center;">{text_html}</p>'
    )


def _p(text_html: str, *, center: bool = False) -> str:
    align = "center" if center else "left"
    return (
        f'<p style="margin:0 0 16px;font-family:{FONT};font-size:15px;line-height:24px;'
        f'color:{INK};text-align:{align};">{text_html}</p>'
    )


def _note(text_html: str) -> str:
    return (
        f'<p style="margin:0;font-family:{FONT};font-size:13px;line-height:20px;'
        f'color:{LIGHT};text-align:center;">{text_html}</p>'
    )


def _label(text: str) -> str:
    return (
        f'<p style="margin:0 0 12px;font-family:{FONT};font-size:12px;font-weight:600;'
        f'letter-spacing:0.6px;text-transform:uppercase;color:{LIGHT};">{text}</p>'
    )


def _divider() -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td style="padding:32px 0;"><div style="height:1px;line-height:1px;font-size:1px;background-color:{LINE};">&nbsp;</div></td></tr>'
        "</table>"
    )


def _panel(inner_html: str, *, padding: str = "28px 24px") -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td style="background-color:{CANVAS};border-radius:12px;padding:{padding};font-family:{FONT};">'
        f"{inner_html}</td></tr></table>"
    )


def _rows(rows: list[tuple[str, str]]) -> str:
    """Receipt-style label / value rows separated by hairlines. Values must be pre-escaped."""
    html = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
    for i, (label, value) in enumerate(rows):
        border = "" if i == 0 else f"border-top:1px solid {LINE};"
        html += (
            "<tr>"
            f'<td valign="top" style="{border}padding:14px 16px 14px 0;font-family:{FONT};font-size:14px;'
            f'line-height:20px;color:{GREY};white-space:nowrap;">{label}</td>'
            f'<td valign="top" align="right" style="{border}padding:14px 0;font-family:{FONT};font-size:14px;'
            f'line-height:20px;color:{INK};font-weight:500;">{value}</td>'
            "</tr>"
        )
    return html + "</table>"


def _button(label: str, href: str) -> str:
    """Centred pill button in the brand colour (hover handled by the .btn class)."""
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center" style="margin:0 auto;">'
        f'<tr><td class="btn" align="center" style="background-color:{BRAND};border-radius:24px;">'
        f'<a href="{_e(href)}" style="display:inline-block;padding:14px 30px;font-family:{FONT};font-size:15px;'
        f'font-weight:600;color:{WHITE};text-decoration:none;border-radius:24px;">{label}</a>'
        "</td></tr></table>"
    )


def _app_url() -> str | None:
    """Optional link to the web app; set FRONTEND_URL in settings to show call-to-action buttons."""
    return getattr(settings, "FRONTEND_URL", None)


# ---------------------------------------------------------------------------
# Template renderers
# ---------------------------------------------------------------------------

def _render_welcome_email(first_name: str) -> tuple[str, str, str]:
    subject = f"Welcome to Evvent, {first_name}"

    text_body = (
        f"Hi {first_name},\n\n"
        "Welcome to Evvent. Your account is ready.\n"
        "Discover events near you, book tickets in seconds, or host your own.\n\n"
        f"Questions? Reply to this email or write to {SUPPORT_EMAIL}.\n\n"
        "The Evvent Team"
    )

    name = _e(first_name)
    features = [
        ("Discover", "Find what's happening near you."),
        ("Book", "Get tickets in a few taps."),
        ("Host", "Create and sell tickets to your own events."),
    ]
    feature_rows = ""
    for i, (title, desc) in enumerate(features, start=1):
        border = "" if i == 1 else f"border-top:1px solid {LINE};"
        feature_rows += (
            "<tr>"
            f'<td valign="top" width="52" style="{border}padding:18px 0;">'
            f'<div style="width:38px;height:38px;line-height:38px;border-radius:50%;background-color:{BRAND_SOFT};'
            f'color:{BRAND};font-family:{FONT};font-size:15px;font-weight:700;text-align:center;">{i}</div></td>'
            f'<td valign="middle" style="{border}padding:18px 0;font-family:{FONT};">'
            f'<div style="font-size:15px;line-height:22px;font-weight:600;color:{INK};">{title}</div>'
            f'<div style="font-size:14px;line-height:20px;color:{GREY};">{desc}</div>'
            "</td></tr>"
        )

    url = _app_url()
    cta = (
        '<div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>' + _button("Explore events", url)
        if url
        else ""
    )

    body_html = (
        _heading(f"Welcome to Evvent,<br />{name}.")
        + _lead("Your account is ready. Great experiences are a few taps away.")
        + '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        + f"{feature_rows}</table>"
        + cta
        + _divider()
        + _note(
            "Questions? Just reply to this email.<br />"
            f'<a href="mailto:{SUPPORT_EMAIL}" style="color:{BLUE};text-decoration:none;">{SUPPORT_EMAIL}</a>'
        )
    )

    return subject, text_body, _wrap(body_html, preheader="Your Evvent account is ready.")


def _render_forgot_password_email(
    first_name: str,
    reset_token: str,
    expires_minutes: int,
) -> tuple[str, str, str]:
    subject = "Reset your Evvent password"
    reset_link = f"{settings.PASSWORD_RESET_URL}?token={quote(reset_token, safe='')}"

    text_body = (
        f"Hi {first_name},\n\n"
        "We received a request to reset your Evvent password.\n"
        f"Choose a new password here: {reset_link}\n\n"
        f"Or use this reset code: {reset_token}\n\n"
        f"The link and code expire in {expires_minutes} minutes.\n"
        "If you didn't request this, you can ignore this email. Your password will not change.\n\n"
        "The Evvent Team"
    )

    body_html = (
        _heading("Reset your Password with the Link Below")
        + _lead(
            f"Hi {_e(first_name)}, thank you for choosing Evvent. "
            "We received a request to reset your password — use the button "
            f"below to choose a new one. This link expires in {int(expires_minutes)} minutes."
        )
        + _button("Reset password", reset_link)
        # + _p("Or use this reset code:", center=True)
        # + _panel(
        #     f'<div style="font-family:{MONO};font-size:15px;line-height:22px;font-weight:600;'
        #     f'word-break:break-all;color:{BRAND};text-align:center;">{_e(reset_token)}</div>',
        #     padding="28px 16px",
        # )
        + _divider()
        + _note("Didn't request this? You can safely ignore this email. Your password will not change.")
    )

    return subject, text_body, _wrap(body_html, preheader=f"Your reset link expires in {expires_minutes} minutes.")


def _render_password_reset_success_email(first_name: str) -> tuple[str, str, str]:
    subject = "Your Evvent password was changed"

    text_body = (
        f"Hi {first_name},\n\n"
        "Your Evvent password was changed successfully.\n"
        f"If you didn't make this change, contact us right away at {SUPPORT_EMAIL}.\n\n"
        "The Evvent Team"
    )

    body_html = (
        _heading("Your password was changed.")
        + _lead(f"Hi {_e(first_name)}, you can now sign in to Evvent with your new password.")
        + _panel(
            _p(
                "Didn't make this change? Contact us right away at "
                f'<a href="mailto:{SUPPORT_EMAIL}" style="color:{BLUE};text-decoration:none;">{SUPPORT_EMAIL}</a> '
                "so we can secure your account.",
                center=True,
            ).replace("margin:0 0 16px", "margin:0")
        )
    )

    return subject, text_body, _wrap(body_html, preheader="Your Evvent password was updated.")


def staff_invite_url(token: str) -> str:
    base = settings.STAFF_INVITE_URL or f"{settings.FRONTEND_BASE_URL.rstrip('/')}/staff-invite"
    return f"{base}?token={quote(token, safe='')}"


def _render_staff_invite_email(
    *,
    full_name: str,
    invited_by: str,
    event_title: str,
    event_date: str,
    event_location: str | None,
    to_email: str,
    accept_url: str,
    expires_days: int,
) -> tuple[str, str, str]:
    subject = f"{invited_by} invited you to help run {event_title}"

    text_body = (
        f"Hi {full_name},\n\n"
        f"{invited_by} invited you to be check-in staff for '{event_title}'.\n\n"
        f"Date: {event_date}\n"
        + (f"Location: {event_location}\n" if event_location else "")
        + "\nYou'll be able to scan tickets, check guests in and see the guest list for this event.\n\n"
        f"Accept the invite: {accept_url}\n\n"
        f"Log in or create an account with {to_email} to accept. "
        f"The link expires in {expires_days} days.\n"
        "Not expecting this? You can ignore this email.\n\n"
        "The Evvent Team"
    )

    rows = [("Event", _e(event_title)), ("Date", _e(event_date))]
    if event_location:
        rows.append(("Location", _e(event_location)))

    body_html = (
        _heading(f"Help run {_e(event_title)}.")
        + _lead(
            f"Hi {_e(full_name)}, <strong>{_e(invited_by)}</strong> invited you to be check-in staff. "
            "You'll be able to scan tickets, check guests in and see the guest list for this event."
        )
        + _panel(_rows(rows), padding="8px 24px")
        + '<div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>'
        + _button("Accept invite", accept_url)
        + _divider()
        + _note(
            f"Log in or create an account with <strong>{_e(to_email)}</strong> to accept. "
            f"The link expires in {int(expires_days)} days. Not expecting this? You can ignore this email."
        )
    )

    return subject, text_body, _wrap(body_html, preheader=f"You're invited to help run {event_title}.")


# ---------------------------------------------------------------------------
# Booking confirmation (ticket) email
# ---------------------------------------------------------------------------

_T_FONT = "'Segoe UI',Helvetica,Arial,sans-serif"


def _ticket_cell(label: str, value_html: str, *, side: str) -> str:
    """One half-width detail cell in the ticket card (side: 'left' or 'right')."""
    pad = "16px 12px 16px 0" if side == "left" else "16px 0 16px 12px"
    return (
        f'<td class="stack" width="50%" valign="top" style="border-top:1px solid #dbe6ee; padding:{pad};">'
        f'<p style="margin:0 0 4px 0; font-family:{_T_FONT}; font-size:12px; color:#5b7083;">{label}</p>'
        f'<p style="margin:0; font-family:{_T_FONT}; font-size:16px; font-weight:600; color:#10324a;">{value_html}</p>'
        "</td>"
    )


def _render_booking_confirmation_email(
    *,
    attendee_name: str,
    event_title: str,
    event_date: str,
    event_location: str,
    event_duration: str,
    ticket_type_name: str,
    quantity: int,
    total_amount: int,  # in kobo; 0 = free
    order_ref: str,
    all_attendees: list[dict],  # [{"name": str, "email": str}]
    qr_code_base64: str | None = None,
    host_name: str | None = None,
    host_phone: str | None = None,
    ticket_number: int | None = None,
    booking_url: str | None = None,
) -> tuple[str, str, str]:
    subject = f"Your ticket for {event_title}"

    quantity = max(int(quantity), 1)
    ticket_number = ticket_number or 1
    is_free = total_amount == 0
    price_display = "Free" if is_free else f"₦{total_amount / quantity / 100:,.2f}"

    # event_date arrives as "Saturday, November 7 2026 · 10:00 AM"
    date_part, _, time_part = event_date.partition(" · ")
    time_part = time_part or "See event page"
    if event_duration:
        time_part = f"{time_part} ({event_duration})"

    contact_text = (
        f"{host_name} · {host_phone}" if host_name and host_phone else host_phone
    )

    text_body = (
        f"Hi {attendee_name},\n\n"
        f"Your ticket for '{event_title}' is confirmed.\n\n"
        f"Ticket {ticket_number} of {quantity}\n"
        f"Ref: {order_ref}\n"
        f"Date: {date_part}\n"
        f"Time: {time_part}\n"
        f"Location: {event_location}\n"
        f"Ticket type: {ticket_type_name}\n"
        f"Price: {price_display}\n"
        + (f"Organizer contact: {contact_text}\n" if host_phone else "")
        + (f"View your booking: {booking_url}\n" if booking_url else "")
        + "\n"
        "Show the QR code in this email (or your booking reference) at the entrance.\n\n"
        "See you there,\nThe myevvnt Team"
    )

    organizer_row = ""
    if host_phone:
        organizer_row = (
            '<tr><td colspan="2" style="border-top:1px solid #dbe6ee; padding:16px 0 20px 0;">'
            f'<p style="margin:0 0 4px 0; font-family:{_T_FONT}; font-size:12px; color:#5b7083;">Organizer contact</p>'
            f'<p style="margin:0; font-family:{_T_FONT}; font-size:16px; font-weight:600; color:#10324a;">'
            + (f"{_e(host_name)} &middot; " if host_name else "")
            + f'<a href="tel:{_e(host_phone.replace(" ", ""))}" style="color:#10324a;">{_e(host_phone)}</a>'
            "</p></td></tr>"
        )

    qr_section = ""
    if qr_code_base64:
        # Keep the <img src="cid:evvent_qr" prefix on one line: the Brevo sender
        # rewrites it to the public QR URL (or a fallback note).
        qr_section = f"""
          <tr>
            <td bgcolor="#ffffff" class="px" align="center" style="background-color:#ffffff; padding:32px 40px 8px 40px;">
              <p style="margin:0 0 4px 0; font-family:{_T_FONT}; font-size:16px; font-weight:700; color:#10324a;">Scan at the entrance</p>
              <p style="margin:0 0 20px 0; font-family:{_T_FONT}; font-size:14px; line-height:20px; color:#5b7083;">Hold your screen up or show a printout. Brighten your screen if needed.</p>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border:2px dashed #1c8cc8; border-radius:16px; background-color:#ffffff;">
                <tr>
                  <td align="center" style="padding:16px;">
                    <img src="cid:evvent_qr" class="qr-img" width="200" height="200" alt="Your entry QR code" style="display:block; width:200px; height:200px; background-color:#f6fafd;" />
                  </td>
                </tr>
              </table>
              <p style="margin:16px 0 0 0; font-family:'Courier New',Courier,monospace; font-size:12px; letter-spacing:0.5px; color:#5b7083; word-break:break-all;">Ref: {_e(order_ref)}</p>
            </td>
          </tr>"""
    else:
        qr_section = f"""
          <tr>
            <td bgcolor="#ffffff" class="px" align="center" style="background-color:#ffffff; padding:32px 40px 8px 40px;">
              <p style="margin:0 0 4px 0; font-family:{_T_FONT}; font-size:16px; font-weight:700; color:#10324a;">Show this reference at the entrance</p>
              <p style="margin:8px 0 0 0; font-family:'Courier New',Courier,monospace; font-size:22px; font-weight:700; letter-spacing:2px; color:#10324a;">{_e(order_ref)}</p>
            </td>
          </tr>"""

    button_section = ""
    if booking_url:
        button_section = f"""
          <tr>
            <td bgcolor="#ffffff" class="px" align="center" style="background-color:#ffffff; padding:24px 40px 8px 40px;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td align="center" bgcolor="#1c8cc8" style="background-color:#1c8cc8; border-radius:999px;">
                    <a href="{_e(booking_url)}" target="_blank" style="display:inline-block; padding:14px 32px; font-family:{_T_FONT}; font-size:15px; font-weight:600; color:#ffffff; text-decoration:none; border-radius:999px;">View my booking</a>
                  </td>
                </tr>
              </table>
            </td>
          </tr>"""

    preheader = (
        f"Your ticket for {event_title} is confirmed. "
        "Show the QR code below at the entrance."
    )

    html_body = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta http-equiv="X-UA-Compatible" content="IE=edge" />
    <meta name="color-scheme" content="light" />
    <meta name="supported-color-schemes" content="light" />
    <title>Ticket confirmation</title>
    <style>
      body {{ margin: 0; padding: 0; width: 100% !important; -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
      table {{ border-collapse: collapse; mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
      img {{ border: 0; outline: none; text-decoration: none; -ms-interpolation-mode: bicubic; display: block; }}
      a {{ text-decoration: none; }}
      @media only screen and (max-width: 620px) {{
        .container {{ width: 100% !important; }}
        .px {{ padding-left: 20px !important; padding-right: 20px !important; }}
        .stack {{ display: block !important; width: 100% !important; padding-left: 0 !important; padding-right: 0 !important; }}
        .qr-img {{ width: 180px !important; height: 180px !important; }}
        .h1 {{ font-size: 24px !important; line-height: 30px !important; }}
      }}
    </style>
  </head>
  <body style="margin: 0; padding: 0; background-color: #efecd9">
    <div
      style="
        display: none;
        max-height: 0;
        overflow: hidden;
        opacity: 0;
        mso-hide: all;
        color: #efecd9;
        font-size: 1px;
        line-height: 1px;
      "
    >
      {_e(preheader)}
      &nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;
    </div>

    <table
      role="presentation"
      width="100%"
      cellpadding="0"
      cellspacing="0"
      border="0"
      bgcolor="#efecd9"
      style="background-color: #efecd9"
    >
      <tr>
        <td align="center" style="padding: 32px 12px">
          <table
            role="presentation"
            class="container"
            width="600"
            cellpadding="0"
            cellspacing="0"
            border="0"
            style="width: 600px; max-width: 600px"
          >
            <!-- Header -->
            <tr>
              <td
                bgcolor="#126a97"
                class="px"
                style="
                  background-color: #126a97;
                  border-radius: 16px 16px 0 0;
                  padding: 2px 0px;
                "
              >
                <table
                  role="presentation"
                  cellpadding="0"
                  cellspacing="0"
                  border="0"
                  width="100%"
                >
                  <tr>
                    <!-- Logo -->
                    <!-- <td align="center" valign="middle" style="padding: 0">
                      <img
                        src="https://res.cloudinary.com/dqqeeocay/image/upload/v1796724110/myevvnt-logo_b2ba7r.png"
                        width="44"
                        height="44"
                        alt="myevvnt logo"
                        style="
                          display: block;
                          width: 44px;
                          height: 44px;
                          border: 0;
                        "
                      />
                    </td> -->
                    <div style="width: 160px; margin: 0 auto">
                      <img
                        src="https://res.cloudinary.com/dqqeeocay/image/upload/v1796724110/myevvnt-logo_b2ba7r.png"
                        alt="logo"
                        style="width: 100%; height: 100%; object-fit: contain"
                      />
                    </div>

                    <!-- Brand name -->
                    <!-- <td
                      valign="middle"
                      style="padding-left:10px; font-family:{_T_FONT}; font-size:20px; font-weight:600; letter-spacing:-0.2px; color:#ffffff;"
                    >
                      myevvnt
                    </td> -->
                  </tr>
                </table>
              </td>
            </tr>

            <!-- Accent stripe -->
            <tr>
              <td
                height="4"
                bgcolor="#fbd046"
                style="
                  background-color: #fbd046;
                  height: 4px;
                  line-height: 4px;
                  font-size: 4px;
                "
              >
                &nbsp;
              </td>
            </tr>

            <!-- Body -->
            <tr>
              <td
                bgcolor="#ffffff"
                class="px"
                style="background-color: #ffffff; padding: 40px 40px 8px 40px"
              >
                <p
                  style="margin:0 0 8px 0; font-family:{_T_FONT}; font-size:13px; font-weight:600; letter-spacing:1.5px; text-transform:uppercase; color:#1c8cc8;"
                >
                  You're going
                </p>
                <h1
                  class="h1"
                  style="margin:0 0 16px 0; font-family:{_T_FONT}; font-size:28px; line-height:34px; font-weight:700; color:#10324a;"
                >
                  {_e(event_title)}
                </h1>
                <p
                  style="margin:0; font-family:{_T_FONT}; font-size:16px; line-height:24px; color:#35506a;"
                >
                  Hi
                  <strong style="color: #10324a">{_e(attendee_name)}</strong>,
                  your booking is confirmed and this ticket is yours. Keep this
                  email handy and show the QR code below when you arrive.
                </p>
              </td>
            </tr>

            <!-- Ticket details -->
            <tr>
              <td
                bgcolor="#ffffff"
                class="px"
                style="background-color: #ffffff; padding: 28px 40px 0 40px"
              >
                <table
                  role="presentation"
                  width="100%"
                  cellpadding="0"
                  cellspacing="0"
                  border="0"
                  style="
                    border: 1px solid #dbe6ee;
                    border-radius: 14px;
                    background-color: #f6fafd;
                  "
                >
                  <tr>
                    <td
                      style="padding:22px 24px 6px 24px; font-family:{_T_FONT}; font-size:12px; font-weight:600; letter-spacing:1.5px; text-transform:uppercase; color:#5b7083;"
                    >
                      Ticket {int(ticket_number)} of {quantity}
                    </td>
                  </tr>
                  <tr>
                    <td
                      style="padding:0 24px 18px 24px; font-family:{_T_FONT}; font-size:20px; font-weight:700; color:#10324a;"
                    >
                      {_e(attendee_name)}
                    </td>
                  </tr>
                  <tr>
                    <td style="padding: 0 24px">
                      <table
                        role="presentation"
                        width="100%"
                        cellpadding="0"
                        cellspacing="0"
                        border="0"
                      >
                        <tr>
                          {_ticket_cell("Date", _e(date_part), side="left")}
                          {_ticket_cell("Time", _e(time_part), side="right")}
                        </tr>
                        <tr>
                          {_ticket_cell("Ticket type", _e(ticket_type_name),
                          side="left")} {_ticket_cell("Price",
                          _e(price_display), side="right")}
                        </tr>
                        <tr>
                          <td
                            colspan="2"
                            style="
                              border-top: 1px solid #dbe6ee;
                              padding: 16px 0 20px 0;
                            "
                          >
                            <p
                              style="margin:0 0 4px 0; font-family:{_T_FONT}; font-size:12px; color:#5b7083;"
                            >
                              Location
                            </p>
                            <p
                              style="margin:0; font-family:{_T_FONT}; font-size:16px; font-weight:600; color:#10324a;"
                            >
                              {_e(event_location)}
                            </p>
                          </td>
                        </tr>
                        {organizer_row}
                      </table>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            {qr_section} {button_section}

            <!-- Notes -->
            <tr>
              <td
                bgcolor="#ffffff"
                class="px"
                style="
                  background-color: #ffffff;
                  padding: 28px 40px 40px 40px;
                  border-radius: 0 0 16px 16px;
                "
              >
                <table
                  role="presentation"
                  width="100%"
                  cellpadding="0"
                  cellspacing="0"
                  border="0"
                  style="background-color: #fff8dc; border-radius: 12px"
                >
                  <tr>
                    <td
                      style="padding:14px 18px; font-family:{_T_FONT}; font-size:13px; line-height:19px; color:#7a5a00;"
                    >
                      <strong>Good to know:</strong> this QR code is personal to
                      this ticket. Please don't share it publicly, as it can
                      only be used to enter once.
                    </td>
                  </tr>
                </table>
              </td>
            </tr>

            <!-- Spacer -->
            <tr>
              <td
                height="16"
                style="height: 16px; line-height: 16px; font-size: 16px"
              >
                &nbsp;
              </td>
            </tr>

            <!-- Footer -->
            <tr>
              <td
                bgcolor="#0d4566"
                align="center"
                class="px"
                style="
                  background-color: #0d4566;
                  border-radius: 16px;
                  padding: 28px 40px;
                "
              >
                <p
                  style="margin:0 0 6px 0; font-family:{_T_FONT}; font-size:14px; font-weight:600; color:#ffffff;"
                >
                  Questions about your ticket?
                </p>
                <p
                  style="margin:0 0 16px 0; font-family:{_T_FONT}; font-size:13px; line-height:19px; color:#b9d3e3;"
                >
                  Reach us at
                  <a
                    href="mailto:{SUPPORT_EMAIL}"
                    style="color: #fbd046; text-decoration: underline"
                    >{SUPPORT_EMAIL}</a
                  >
                </p>
                <p
                  style="margin:0; font-family:{_T_FONT}; font-size:12px; color:#8fb3c9;"
                >
                  &copy; myevvnt. All rights reserved.
                </p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""

    return subject, text_body, html_body


# ---------------------------------------------------------------------------
# Booking received (awaiting payment)
# ---------------------------------------------------------------------------

def _render_booking_received_email(
    *,
    buyer_name: str,
    event_title: str,
    event_date: str,
    event_location: str,
    ticket_type_name: str,
    quantity: int,
    total_amount: int,  # in kobo
    order_ref: str,
) -> tuple[str, str, str]:
    subject = f"Booking received for {event_title} - payment needed"
    amount_display = f"₦{total_amount / 100:,.2f}"
    next_step = (
        "Your tickets are not reserved until you pay. If you have already paid, "
        "there is nothing more to do. We will email the tickets to each attendee "
        "once your payment is confirmed."
    )

    text_body = (
        f"Hi {buyer_name},\n\n"
        f"We have received your booking for '{event_title}'. It is awaiting payment.\n\n"
        f"Booking Ref: {order_ref}\n"
        f"Date: {event_date}\n"
        f"Location: {event_location}\n"
        f"Ticket: {ticket_type_name} x {quantity}\n"
        f"Total: {amount_display}\n\n"
        f"{next_step}\n\n"
        "The Evvent Team"
    )

    body_html = (
        _heading("We've got your booking.")
        + _lead(
            f"Hi {_e(buyer_name)}, your booking for <strong>{_e(event_title)}</strong> "
            "is awaiting payment."
        )
        + _label("Booking details")
        + _rows([
            ("Booking reference", _e(order_ref)),
            ("Date &amp; time", _e(event_date)),
            ("Location", _e(event_location)),
            ("Ticket", f"{_e(ticket_type_name)} &times; {int(quantity)}"),
            ("Total", amount_display),
        ])
        + _divider()
        + _note(next_step)
    )

    return subject, text_body, _wrap(body_html, preheader=f"Booking {order_ref} is awaiting payment.")


def send_booking_received_email(*, to_email: str, buyer_name: str, **details) -> None:
    subject, text_body, html_body = _render_booking_received_email(
        buyer_name=buyer_name, **details
    )
    _send(to_email, buyer_name, subject, text_body, html_body, log_label="booking received email")


# ---------------------------------------------------------------------------
# Organizer booking notification
# ---------------------------------------------------------------------------

def _render_organizer_booking_notification_email(
    *,
    organizer_name: str,
    event_title: str,
    event_date: str,
    buyer_name: str,
    buyer_email: str,
    ticket_type_name: str,
    quantity: int,
    total_amount: int,  # in kobo; 0 = free
    order_ref: str,
) -> tuple[str, str, str]:
    subject = f"New booking for {event_title}"

    is_free = total_amount == 0
    amount_display = "Free" if is_free else f"₦{total_amount / 100:,.2f}"
    ticket_word = "ticket" if quantity == 1 else "tickets"

    text_body = (
        f"Hi {organizer_name},\n\n"
        f"Great news! {buyer_name} just booked {quantity} {ticket_word} for '{event_title}'.\n\n"
        f"Booking Ref: {order_ref}\n"
        f"Buyer: {buyer_name} ({buyer_email})\n"
        f"Ticket: {ticket_type_name} x {quantity}\n"
        f"Total: {amount_display}\n\n"
        "Log in to your Evvent dashboard to view all bookings.\n\n"
        "The Evvent Team"
    )

    total_html = (
        f'<span style="color:{GREEN};font-weight:600;">Free</span>'
        if is_free
        else f'<span style="font-weight:600;">{amount_display}</span>'
    )

    details = _rows([
        ("Event", _e(event_title)),
        ("Date &amp; time", _e(event_date)),
        ("Buyer", f'{_e(buyer_name)} &lt;<a href="mailto:{_e(buyer_email)}" style="color:{BLUE};">{_e(buyer_email)}</a>&gt;'),
        ("Ticket", f"{_e(ticket_type_name)} &times; {int(quantity)}"),
        ("Revenue", total_html),
    ])

    body_html = (
        _heading("New booking!")
        + _lead(
            f"Hi {_e(organizer_name)}, someone just booked {int(quantity)} {ticket_word} "
            f"for <strong>{_e(event_title)}</strong>."
        )
        + '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td style="background-color:{NAV};border-radius:14px;padding:26px 24px;font-family:{FONT};">'
        f'<div style="font-size:12px;font-weight:600;letter-spacing:0.6px;text-transform:uppercase;'
        f'color:{BRAND_SOFT};text-align:center;margin-bottom:8px;">Booking reference</div>'
        f'<div class="ref" style="font-family:{MONO};font-size:26px;line-height:32px;font-weight:600;'
        f'letter-spacing:3px;color:{WHITE};text-align:center;">{_e(order_ref)}</div>'
        "</td></tr></table>"
        + '<div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>'
        + _label("Booking details")
        + details
        + _divider()
        + _note("Log in to your Evvent dashboard to manage all bookings for this event.")
    )

    return subject, text_body, _wrap(body_html, preheader=f"New booking {order_ref} for {event_title}.")


def send_organizer_booking_notification_email(
    *,
    to_email: str,
    organizer_name: str,
    event_title: str,
    event_date: str,
    buyer_name: str,
    buyer_email: str,
    ticket_type_name: str,
    quantity: int,
    total_amount: int,
    order_ref: str,
) -> None:
    subject, text_body, html_body = _render_organizer_booking_notification_email(
        organizer_name=organizer_name,
        event_title=event_title,
        event_date=event_date,
        buyer_name=buyer_name,
        buyer_email=buyer_email,
        ticket_type_name=ticket_type_name,
        quantity=quantity,
        total_amount=total_amount,
        order_ref=order_ref,
    )
    _send(to_email, organizer_name, subject, text_body, html_body, log_label="organizer booking notification email")


# ---------------------------------------------------------------------------
# Contact form message (sent to the support inbox)
# ---------------------------------------------------------------------------

def _render_contact_message_email(
    *,
    sender_name: str,
    sender_email: str,
    topic: str | None,
    message: str,
) -> tuple[str, str, str]:
    topic_display = topic or "General enquiry"
    subject = f"[Contact] {topic_display} from {sender_name}"

    text_body = (
        f"New message from the contact form.\n\n"
        f"Name: {sender_name}\n"
        f"Email: {sender_email}\n"
        f"Topic: {topic_display}\n\n"
        f"{message}\n\n"
        "Reply to this email to answer them directly."
    )

    message_html = _e(message).replace("\n", "<br />")
    body_html = (
        _heading("New contact message")
        + _lead("Someone sent a message through the contact form. Reply to this email to answer them directly.")
        + _label("From")
        + _rows([
            ("Name", _e(sender_name)),
            ("Email", f'<a href="mailto:{_e(sender_email)}" style="color:{BLUE};">{_e(sender_email)}</a>'),
            ("Topic", _e(topic_display)),
        ])
        + _divider()
        + _label("Message")
        + _panel(
            f'<div style="font-family:{FONT};font-size:15px;line-height:23px;color:{INK};'
            f'word-break:break-word;">{message_html}</div>',
            padding="20px 22px",
        )
    )
    return subject, text_body, _wrap(body_html, preheader=f"{sender_name}: {message[:90]}")


def send_contact_message_email(
    *,
    inbox_email: str,
    sender_name: str,
    sender_email: str,
    topic: str | None,
    message: str,
) -> None:
    subject, text_body, html_body = _render_contact_message_email(
        sender_name=sender_name, sender_email=sender_email, topic=topic, message=message,
    )
    _send(
        inbox_email, "Support", subject, text_body, html_body,
        log_label="contact message email",
        reply_to=(sender_name, sender_email),
    )


# ---------------------------------------------------------------------------
# sender
# ---------------------------------------------------------------------------

def _send_via_brevo(
    to_email: str,
    to_name: str,
    subject: str,
    text_body: str,
    html_body: str,
    *,
    log_label: str,
    inline_images: dict[str, bytes] | None,
    image_urls: dict[str, str] | None,
    reply_to: tuple[str, str] | None = None,
) -> None:
    """
    Send through Brevo's HTTPS API, which works on hosts that block SMTP ports.

    Brevo doesn't support CID images. Each one is loaded from its public URL
    instead, and only attached when there is no URL to load it from.
    """
    if not settings.BREVO_SENDER_EMAIL:
        raise RuntimeError("BREVO_SENDER_EMAIL is not configured")

    attachments = []
    for cid, img_bytes in (inline_images or {}).items():
        url = (image_urls or {}).get(cid)
        if url:
            html_body = html_body.replace(f"cid:{cid}", _e(url))
        else:
            html_body = re.sub(
                rf'<img src="cid:{re.escape(cid)}"[^>]*>',
                "Your QR code is attached to this email.",
                html_body,
            )
            # Only attach when the image can't be shown in the body, otherwise
            # email apps display the QR code twice.
            attachments.append(
                {"name": f"{cid}.png", "content": base64.b64encode(img_bytes).decode()}
            )

    payload = {
        "sender": {
            "email": settings.BREVO_SENDER_EMAIL,
            "name": settings.BREVO_SENDER_NAME,
        },
        "to": [{"email": to_email, "name": to_name}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": html_body,
    }
    if attachments:
        payload["attachment"] = attachments
    if reply_to:
        payload["replyTo"] = {"name": reply_to[0], "email": reply_to[1]}

    try:
        resp = httpx.post(
            "https://api.brevo.com/v3/smtp/email",
            json=payload,
            headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"},
            timeout=30,
        )
        if resp.is_error:
            # Brevo's reason (bad key, blocked IP, unverified sender...)
            logger.error("Brevo HTTP %s: %s", resp.status_code, resp.text[:500])
        resp.raise_for_status()
    except Exception:
        logger.exception("%s failed via Brevo for recipient %s", log_label, to_email)
        raise

    logger.info("%s accepted by Brevo for %s", log_label, to_email)


def _send(
    to_email: str,
    to_name: str,
    subject: str,
    text_body: str,
    html_body: str,
    *,
    log_label: str,
    inline_images: dict[str, bytes] | None = None,
    image_urls: dict[str, str] | None = None,
    reply_to: tuple[str, str] | None = None,
) -> None:
    """
    Send an email via Brevo when its API key is set, otherwise via SMTP.

    ``image_urls`` maps the same CID names to public URLs, used only by Brevo.

    ``inline_images`` maps CID names (e.g. ``"evvent_qr"``) to raw PNG bytes.
    The HTML should reference them as ``<img src="cid:evvent_qr">``.
    When provided the message is built as ``multipart/related`` so the images
    are embedded and rendered by all major email clients (including Gmail).
    """
    if settings.BREVO_API_KEY:
        _send_via_brevo(
            to_email, to_name, subject, text_body, html_body,
            log_label=log_label, inline_images=inline_images, image_urls=image_urls,
            reply_to=reply_to,
        )
        return

    if not settings.SMTP_USERNAME or not settings.SMTP_PASSWORD:
        raise RuntimeError("SMTP credentials are not configured")

    from_addr = formataddr((settings.SMTP_FROM_NAME, settings.SMTP_FROM_EMAIL))
    to_addr = formataddr((to_name, to_email))

    if inline_images:
        # Build multipart/related so CID-referenced images render in all clients
        outer = MIMEMultipart("related")
        outer["Subject"] = subject
        outer["From"] = from_addr
        outer["To"] = to_addr

        alt = MIMEMultipart("alternative")
        outer.attach(alt)
        alt.attach(MIMEText(text_body, "plain"))
        alt.attach(MIMEText(html_body, "html"))

        for cid, img_bytes in inline_images.items():
            img = MIMEImage(img_bytes, "png")
            img.add_header("Content-ID", f"<{cid}>")
            img.add_header("Content-Disposition", "inline", filename=f"{cid}.png")
            outer.attach(img)

        message = outer
    else:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = from_addr
        message["To"] = to_addr
        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")

    if reply_to:
        message["Reply-To"] = formataddr(reply_to)

    try:
        with smtplib.SMTP(
            settings.SMTP_HOST,
            settings.SMTP_PORT,
            timeout=30,
        ) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(
                settings.SMTP_USERNAME,
                settings.SMTP_PASSWORD.replace(" ", ""),
            )
            server.send_message(message)

        logger.info(
            "%s accepted by Gmail SMTP for %s",
            log_label,
            to_email,
        )

    except Exception:
        logger.exception(
            "%s failed for recipient %s",
            log_label,
            to_email,
        )
        raise

# ---------------------------------------------------------------------------
# Public helpers (signatures unchanged)
# ---------------------------------------------------------------------------

def send_welcome_email(to_email: str, first_name: str) -> None:
    subject, text_body, html_body = _render_welcome_email(first_name)
    _send(to_email, first_name, subject, text_body, html_body, log_label="welcome email")


def send_password_reset_email(
    to_email: str,
    first_name: str,
    reset_token: str,
    expires_minutes: int,
) -> None:
    subject, text_body, html_body = _render_forgot_password_email(first_name, reset_token, expires_minutes)
    _send(to_email, first_name, subject, text_body, html_body, log_label="forgot-password email")


def send_password_reset_success_email(to_email: str, first_name: str) -> None:
    subject, text_body, html_body = _render_password_reset_success_email(first_name)
    _send(to_email, first_name, subject, text_body, html_body, log_label="password-reset-success email")


def send_staff_invite_email(*, to_email: str, full_name: str, token: str, **details) -> None:
    subject, text_body, html_body = _render_staff_invite_email(
        full_name=full_name,
        to_email=to_email,
        accept_url=staff_invite_url(token),
        expires_days=settings.STAFF_INVITE_EXPIRES_DAYS,
        **details,
    )
    _send(to_email, full_name, subject, text_body, html_body, log_label="staff invite email")


def send_booking_confirmation_email(
    *,
    to_email: str,
    attendee_name: str,
    event_title: str,
    event_date: str,
    event_location: str,
    event_duration: str,
    ticket_type_name: str,
    quantity: int,
    total_amount: int,
    order_ref: str,
    all_attendees: list[dict],
    qr_code_base64: str | None = None,
    host_name: str | None = None,
    host_phone: str | None = None,
    qr_code_url: str | None = None,
    ticket_number: int | None = None,
    booking_url: str | None = None,
) -> None:
    subject, text_body, html_body = _render_booking_confirmation_email(
        attendee_name=attendee_name,
        event_title=event_title,
        event_date=event_date,
        event_location=event_location,
        event_duration=event_duration,
        ticket_type_name=ticket_type_name,
        quantity=quantity,
        total_amount=total_amount,
        order_ref=order_ref,
        all_attendees=all_attendees,
        qr_code_base64=qr_code_base64,
        host_name=host_name,
        host_phone=host_phone,
        ticket_number=ticket_number,
        booking_url=booking_url,
    )
    inline_images = (
        {"evvent_qr": base64.b64decode(qr_code_base64)} if qr_code_base64 else None
    )
    _send(
        to_email,
        attendee_name,
        subject,
        text_body,
        html_body,
        log_label="booking confirmation email",
        inline_images=inline_images,
        image_urls={"evvent_qr": qr_code_url} if qr_code_url else None,
    )