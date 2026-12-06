import json
from pathlib import Path

from flask import request
from markupsafe import Markup

ENGLISH = json.loads(Path(__file__).with_name("translations.json").read_text(encoding="utf-8"))


def language():
    return "en" if request.cookies.get("vote_language") == "en" else "zh-CN"


def translated(message, locale, values):
    text = ENGLISH.get(message, message) if locale == "en" else message
    return text.format(**values) if values else text


def localized_attrs(attribute, chinese, english):
    attrs = Markup('data-l10n-{name}-zh="{zh}" data-l10n-{name}-en="{en}"').format(
        name=attribute, zh=chinese, en=english,
    )
    if attribute != "text":
        attrs += Markup(' {name}="{value}"').format(
            name=attribute, value=english if language() == "en" else chinese,
        )
    return attrs


def lattr(attribute, message, **values):
    return localized_attrs(attribute, message.format(**values) if values else message,
                           translated(message, "en", values))


def tr(message, **values):
    return translated(message, language(), values)


def t(message, **values):
    return Markup("<span {}>{}</span>").format(lattr("text", message, **values), tr(message, **values))


def site_title(page, custom):
    chinese_page = custom or page
    english_page = custom or ENGLISH.get(page, page)
    chinese = f"{chinese_page} · 一起投票" if chinese_page else "一起投票"
    english = f"{english_page} · {ENGLISH['一起投票']}" if english_page else ENGLISH["一起投票"]
    return Markup("<title {}>{}</title>").format(
        localized_attrs("text", chinese, english), english if language() == "en" else chinese,
    )


def template_language():
    return {"lang": language(), "t": t, "tr": tr, "lattr": lattr, "site_title": site_title}
