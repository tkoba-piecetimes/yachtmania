# -*- coding: utf-8 -*-
"""data/ の正規化JSONから静的サイト「ヨットマニア」（site/）を生成する。

MVPスコープ: 大学ディレクトリ＋大会カレンダー＋成績PDFリンク集。
成績PDFはpipeline/fetch_pdf_results.pyが表構造の解析を試み、成功した分は
site/results/<id>/ にページ内表示用の結果ページを生成する（艇順位・大学名・
得点など）。レイアウトの都合で解析できなかった分は、従来どおりPDFへの
直リンクのみを掲載する。

URL構造:
  site/index.html                      トップ（新着成績PDF＋直近大会カレンダー）
  site/regions/index.html              水域一覧
  site/regions/<code>/index.html       水域ページ（関東・近畿北陸は大学ディレクトリ付き）
  site/universities/<slug>/index.html  大学ページ
  site/calendar/index.html             大会カレンダー全件
  site/results/index.html              成績PDFリンク全件
  site/results/<id>/index.html         成績ページ（表構造の解析に成功した分のみ）
  site/articles/ 等                    全水域共通コンテンツ（現状は空でも動作する）
"""
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from regions import REGION_ORDER, REGIONS
import lastmod
import postprocess
import related

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SITE = ROOT / "site"
ASSETS = ROOT / "assets"
CONTENT = ROOT / "content" / "articles"
DIAGRAMS = ASSETS / "diagrams"          # 記事内SVG図（![キャプション](diagram:slug)）
GLOSSARY_FILE = DATA / "glossary.json"  # 用語辞典（自動説明）。無ければ機能オフ
GLOSSARY_MAX_PER_ARTICLE = 20

SITE_BASE = "https://yachtmania.jp/"
GA_MEASUREMENT_ID = "G-SMC597ZSPZ"  # GA4「ヨットマニア」専用プロパティ（550004558）
GSC_VERIFICATION = "0X77J6-cDQak8VJkyt1PGegqMjZwEI2HWAYjkwl3OF0"  # Search Console所有権確認トークン（アカウント共通）

NEW_WITHIN_DAYS = 14  # 「新着成績」として表示する検知日からの日数

# ---------------------------------------------------------------- ツナカレ接続導線
# 設計: crm/docs/部活メディア_ツナカレ接続設計_2026-08.md（D1〜D5）

TUNAKARE_UTM_SOURCE = "yachtmania"

TUNAKARE_BASE = {
    "sponsor_top": "https://tunakare.jp/",
    "listing_lp": "https://lp.tunakare.jp/s01/",
    "media_contact": "https://media.tunakare.jp/contact/student/",
    "shukatsu": "https://shukatsu.tunakare.jp/",
    "career": "https://career.tunakare.jp/",
    "biz_guide": "https://career.tunakare.jp/biz/guide",
    "gakuchika": "https://shukatsu.tunakare.jp/download/gakuchika-template",
}


def tunakare_url(base_url: str, campaign: str) -> str:
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source={TUNAKARE_UTM_SOURCE}&utm_medium=referral&utm_campaign={campaign}"


def _gtag_onclick(event: str, position: str, **extra) -> str:
    """クリック計測の onclick 属性。設置場所(position)とページ種別(body の data-page-type)を付ける。"""
    params = "".join(f"{k}:'{v}'," for k, v in extra.items())
    return (f'onclick="window.gtag&&gtag(\'event\',\'{event}\',{{{params}position:\'{position}\','
            'page_type:document.body.dataset.pageType})"')


def tunakare_link(url: str, label: str, cv_event: str, cls: str = "cta",
                   position: str = "sponsor_block") -> str:
    return (f'<a class="{cls}" href="{escape(url)}" target="_blank" rel="noopener sponsored" '
            f'data-cta="{escape(cv_event)}" data-position="{escape(position)}" '
            + _gtag_onclick(cv_event, position) + f">{escape(label)}</a>")


SPONSOR_CTA_URL = tunakare_url(TUNAKARE_BASE["sponsor_top"], "sponsor")
MEDIA_CONTACT_URL = tunakare_url(TUNAKARE_BASE["media_contact"], "media-pr")

# 就活相談の登録ページ（記事末尾・大学ページ末尾の帯の遷移先）。
SHUKATSU_REGISTER_URL = "https://shukatsu.tunakare.jp/register?utm_source=yachtmania&utm_medium=cta&utm_campaign=shukatsu_band"

# D2026-09-09（木場さん決定）: 学生向け主導線を競技名入りガクチカ資料DLに変更
SPORT_NAME: str = "ヨット"
GAKUCHIKA_URL: str = tunakare_url(TUNAKARE_BASE["gakuchika"], "gakuchika-template")
GAKUCHIKA_DATA_URL: str = tunakare_url(TUNAKARE_BASE["gakuchika"], "gakuchika-data")  # データページの学生向け帯

# ---- お問い合わせ（中立リレーAPI経由・運営元秘匿。メディアSNS統合要件定義_2026-08 §3-1）
CONTACT_MEDIA_KEY = "yacht"
CONTACT_RELAY_URL = "https://mania-contact.vercel.app/api/contact"


# ---- 関連記事（pipeline/related.py）のサイト固有設定
# 結果記事（新着成績）: result-<PDF名のローマ字>-<年度>。PDF名に含まれる水域のローマ字を key にする。
REGION_NEWS_KEY = {
    "kanto": "kantou", "kinki-hokuriku": "kinkihokuriku", "kansai": "kansai", "hokkaido": "hokkaidou",
    "tohoku": "touhoku", "chubu": "chuubu", "chugoku": "chuugoku", "shikoku": "shikoku", "kyushu": "kyuushuu",
}
RELATED_NEWS_RE = r"^result-.*?(?P<key>" + "|".join(sorted(REGION_NEWS_KEY.values(), key=len, reverse=True)) + r").*-(?P<ymd>\d{4})$"
# 水域ページ・成績ページ向けの語（related.KIND_TERMS を置き換える）
RELATED_KIND_TERMS = {
    "league": ["水域", "予選", "選手権", "観戦", "日程", "カレンダー", "勢力図"],
    "match": ["観戦", "見方", "順位", "得点", "ローポイント", "捨てレース", "艇種"],
}
# ページ種別ごとの定番ガイド。存在しないslug・比較中ページ（pipeline/holdout.json）・別水域のガイドは自動で無視される。
RELATED_PINS = {
    "league": ["daigaku-yacht-suiiki-yosen-guide", "daigaku-yacht-bu-ichiran-suiiki", "daigaku-yacht-nenkan-schedule-2026",
               "daigaku-yacht-bu-kyougou", "gakusei-yacht-renmei-soshikizu-9suiiki"],
    "match": ["daigaku-yacht-taikai-kansen-mikata", "daigaku-yacht-taikai-tokuten-juni-kettei",
              "daigaku-yacht-taikai-youkou-shiori-mikata", "daigaku-yacht-470-snipe-chigai"],
    "team": ["daigaku-yacht-bu-mikeikensha-guide", "daigaku-yacht-bu-erabikata-checklist",
             "yacht-bu-shukatsu-gakuchika", "yacht-bu-shinro-shushokusaki"],
}
related.configure(news_re=RELATED_NEWS_RE, holdout_file=ROOT / "pipeline" / "holdout.json", pins=RELATED_PINS,
                  kind_terms=RELATED_KIND_TERMS, skip_categories=("大学別成績",))


def build_sponsor_block(*, heading="この部を応援する") -> str:
    """D2改訂版: チームページ（本サイトではハブ型MVPのため大学ページ）の応援ブロック。

    全チーム共通の汎用3導線を表示する。個別部活への協賛ページ直リンク・団体名表示は
    行わない（募集中の部活はツナカレに遷移して初めてわかる設計。案件には締切・停止が
    あり静的サイト側に募集状況を持つと管理不能になるため）。
    """
    body = f'<section class="sponsor"><h2>{escape(heading)} <span class="pr-badge">PR</span></h2>'
    sponsor_top = tunakare_url(TUNAKARE_BASE["sponsor_top"], "sponsor")
    listing_url = tunakare_url(TUNAKARE_BASE["listing_lp"], "listing")
    shukatsu_url = tunakare_url(TUNAKARE_BASE["shukatsu"], "shukatsu")
    biz_guide_url = tunakare_url(TUNAKARE_BASE["biz_guide"], "biz-guide")
    body += (f'<p>この部活・競技を応援したい方へ: '
             f'{tunakare_link(sponsor_top, "ツナカレで協賛募集中の部活を探す →", "cv_sponsor_click", position="sponsor_block_sponsor")}</p>'
             f'<p>この部の学生の方へ: '
             f'{tunakare_link(GAKUCHIKA_URL, f"{SPORT_NAME}部のガクチカ、書き方テンプレ＆例文集（無料PDF）を受け取る", "cv_gakuchika_click", position="sponsor_block_gakuchika")}</p>'
             f'<p class="note">部活と両立できる就活相談もあります: '
             f'{tunakare_link(shukatsu_url, "就活相談（無料・メールで回答） →", "cv_shukatsu_click", cls="cta cta-alt", position="sponsor_block_shukatsu")}</p>'
             f'<p class="note">体育会学生の採用を検討中の企業の方へ: '
             f'{tunakare_link(biz_guide_url, "体育会学生採用ガイド2026（無料資料） →", "cv_guide_click", cls="cta cta-alt", position="sponsor_block_guide")}</p>'
             f'<p class="note">掲載をご希望の部活関係者の方へ: '
             f'{tunakare_link(listing_url, "協賛募集を無料で掲載する →", "cv_listing_click", cls="cta cta-alt", position="sponsor_block_listing")}</p>')
    media_url = tunakare_url(TUNAKARE_BASE["media_contact"], "media-pr")
    body += (f'<p class="note">取材してほしい部活を募集中: '
             f'{tunakare_link(media_url, "取材を依頼する →", "cv_media_pr_click", cls="cta cta-alt", position="sponsor_block_media")}</p>')
    body += '</section>'
    return body


# D3: 記事frontmatterの cta 値ごとのCTA帯
CTA_BANDS = {
    "shukatsu": {
        "heading": f"{SPORT_NAME}部のガクチカ、書き方に困っていませんか",
        "text": "テンプレ＆例文集（無料PDF）をダウンロードできます。",
        "label": f"{SPORT_NAME}部のガクチカ テンプレ＆例文集を受け取る →",
        "base": "gakuchika",
        "campaign": "gakuchika-template",
        "cv": "cv_gakuchika_click",
    },
    "career": {
        "heading": "体育会出身の転職・キャリアを考える",
        "text": "競技経験を活かしたキャリア相談。OB・OGの転職支援を行っています。",
        "label": "キャリア相談を見る →",
        "base": "career",
        "campaign": "career",
        "cv": "cv_career_click",
    },
    "listing": {
        "heading": "遠征費・運営資金でお困りの部活の方へ",
        "text": "協賛募集の掲載は無料。30万円のオープン協賛枠も用意されています。",
        "label": "協賛募集を無料で掲載する →",
        "base": "listing_lp",
        "campaign": "listing",
        "cv": "cv_listing_click",
    },
    "sponsor": {
        "heading": "この部活・競技を応援したい方へ",
        "text": "体育会学生を支援するプラットフォーム「ツナカレ」で、応援できる部活を探せます。",
        "label": "応援できる部活を探す →",
        "base": "sponsor_top",
        "campaign": "sponsor",
        "cv": "cv_sponsor_click",
    },
}


# D2026-09-09: sponsor記事（自動生成の部活紹介）の副帯は、旧・学生向け就活相談から
# 「取材してほしい部活を募集中」（媒体運営への取材依頼導線）に変更。
MEDIA_PR_BAND = {
    "heading": "取材してほしい部活を募集中",
    "text": "あなたの部活・大会を取材してほしい方はこちらからご依頼ください。",
    "label": "取材を依頼する →",
    "cv": "cv_media_pr_click",
}


# 部員（選手・マネージャー・スタッフ）が読む記事の分類。cta: sponsor の記事でも、
# 応援者向けの帯ではなく学生向けのガクチカ資料の帯を出す（frontmatter は変えず分類で決める）。
PLAYER_CATEGORIES = frozenset({"セーリング技術", "メンタル", "体調管理", "怪我・体調", "技術・知識", "栄養", "練習", "道具", "道具・メンテナンス", "道具・用語", "安全", "合宿・遠征", "遠征・合宿"})


# cta: の値から計測の position（cta_band_<種類>）に使う種類名への対応。値が違うものだけ書く。
_CTA_BAND_KINDS = {"shukatsu": "gakuchika"}


def cta_band(cta_value: str | None, category: str | None = None) -> str:
    """記事frontmatterの cta 値ごとのCTA帯。

    cta: sponsor の記事（自動生成の部活紹介）は読者の大半が学生・保護者・OBのため、
    sponsor帯の直後にプラットフォーム（協賛）と取材募集の導線のみを表示する
    （学生向け就活・資料DL導線は載せない）。
    分類が PLAYER_CATEGORIES（部員が読む記事）の cta: sponsor は、協賛の帯の代わりにガクチカ資料の帯を出す。
    計測の position は「cta_band_<種類>」で帯ごとに分ける。
    """
    value = (cta_value or "").strip()
    cfg = CTA_BANDS.get(value)
    if not cfg:
        return ""
    position = f'cta_band_{_CTA_BAND_KINDS.get(value, value)}'
    if value == "sponsor" and category in PLAYER_CATEGORIES:
        cfg = CTA_BANDS["shukatsu"]
        position = "cta_band_gakuchika_player"
    url = tunakare_url(TUNAKARE_BASE[cfg["base"]], cfg["campaign"])
    band = ('<section class="cta-band">'
            f'<p class="pr-badge">PR</p><h2>{escape(cfg["heading"])}</h2>'
            f'<p>{escape(cfg["text"])}</p>'
            f'<p>{tunakare_link(url, cfg["label"], cfg["cv"], position=position)}</p></section>')
    if value == "sponsor":
        band += ('<section class="cta-band cta-band-sub">'
                 f'<p class="pr-badge">PR</p><h2>{escape(MEDIA_PR_BAND["heading"])}</h2>'
                 f'<p>{escape(MEDIA_PR_BAND["text"])}</p>'
                 f'<p>{tunakare_link(MEDIA_CONTACT_URL, MEDIA_PR_BAND["label"], MEDIA_PR_BAND["cv"], cls="cta cta-alt", position="cta_band_media")}</p></section>')
    return band


def shukatsu_cta_band(position: str = "shukatsu_cta_band") -> str:
    """記事末尾と大学ページ末尾に表示する、就活相談の登録ページへの導線CTA帯。
    記事ではcta_band()（記事frontmatterのcta:に応じた既存CTA。未指定なら非表示）とは独立・常時表示で、
    その直後に置く。大学ページでは本文末尾（既存CTA群の後）に1つ置き、
    position を "shukatsu_cta_band_team" にして記事と計測を分ける。
    既存.cta-band/h2が使う左の縦線装飾（border-left）は使わず、紺地の帯で視覚的に区別する。
    2026-11-15決定: 記事末尾とチームページ末尾の帯は就活相談の登録
    """
    heading = "部活を続けながら、就活も進めたい方へ"
    sub = "体育会の学生のための就活相談です。45分のオンラインで、無料で相談できます。"
    return (f'<section class="shukatsu-cta-band" data-cta="cv_shukatsu_click" data-position="{position}">'
            '<span class="pr-tag-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(SHUKATSU_REGISTER_URL)}" rel="noopener" '
            + _gtag_onclick("cv_shukatsu_click", position) + '>無料で就活相談を始める →</a></section>')


SHUKATSU_BANNER_URL_TMPL = "https://shukatsu.tunakare.jp/register?utm_source=yachtmania&utm_medium=banner&utm_campaign=shukatsu_banner_{kind}"
SHUKATSU_BANNER_ALT = {
    "player": "PR ツナカレ就活　ヨット部の学生へ　部活も、就活も、あきらめない。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "career": "PR ツナカレ就活　就活が気になりはじめた大学生へ　ガクチカも自己PRも、無料で相談。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "manage": "PR ツナカレ就活　主務・幹部・マネージャーの学生へ　運営した経験を、ガクチカに。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "general": "PR ツナカレ就活　ヨットが好きな大学生へ　部活に入っていなくても大丈夫。　45分・オンライン・日時を選んで予約　無料で就活相談する",
}

BANNER_CAREER_WORDS = ("就活", "キャリア", "引退")
BANNER_MANAGE_WORDS = ("運営", "資金調達", "マネージャー", "マネジメント", "スタッフ", "新歓")
BANNER_PLAYER_WORDS = ("技術", "怪我", "ポジション", "トレーニング", "栄養", "道具", "用具", "練習", "戦術",
                       "コンディショ", "生活", "メンタル", "基礎スキル", "分析", "部員向け", "体調", "安全",
                       "入部準備", "学生生活", "部活ライフ", "遠征", "合宿")


def banner_kind(category):
    """記事のカテゴリから、記事の終わりに出す就活相談バナーの種類を決める（設計書7章）。
    上から順に見て、どれにも当たらなければ general（結果・記録・観戦・ルール・進路など）。"""
    c = category or ""
    if any(w in c for w in BANNER_CAREER_WORDS):
        return "career"
    if any(w in c for w in BANNER_MANAGE_WORDS):
        return "manage"
    if any(w in c for w in BANNER_PLAYER_WORDS):
        return "player"
    return "general"


def shukatsu_banner(rel, kind):
    """記事末尾の就活相談の画像バナー（PR）。rel はそのページから見たサイトの根元への相対パス。kind は banner_kind() の値。
    チームページの帯は shukatsu_cta_band("shukatsu_cta_band_team") のまま。"""
    pos = f"shukatsu_banner_{kind}"
    return (f'<aside class="shukatsu-banner" data-cta="cv_shukatsu_click" data-position="{pos}" aria-label="PR 就活相談のご案内">'
            f'<a href="{escape(SHUKATSU_BANNER_URL_TMPL.format(kind=kind))}" rel="noopener" '
            + _gtag_onclick("cv_shukatsu_click", pos) + '>'
            f'<picture><source media="(max-width: 600px)" srcset="{rel}assets/shukatsu-banner-{kind}-sp.webp" width="1080" height="720">'
            f'<img src="{rel}assets/shukatsu-banner-{kind}-pc.webp" width="1440" height="360" alt="{escape(SHUKATSU_BANNER_ALT[kind])}" loading="lazy" decoding="async">'
            '</picture></a></aside>')


def sticky_bar() -> str:
    """C: スマホ幅（768px未満）のみ表示する画面下固定バー（チーム/大学ページ・記事ページ用）。"""
    return (
        '<div class="sticky-cta" id="sticky-cta" data-cta="cv_gakuchika_click" data-position="sticky">'
        '<span class="pr-badge">PR</span>'
        f'<span class="sticky-cta-text">{escape(SPORT_NAME)}部のガクチカ テンプレ＆例文集（無料PDF）</span>'
        f'<a class="cta" href="{escape(GAKUCHIKA_URL)}" target="_blank" rel="noopener sponsored" '
        + _gtag_onclick("cv_gakuchika_click", "sticky") + ">受け取る</a>"
        '<button type="button" class="sticky-cta-close" id="sticky-cta-close" aria-label="閉じる">&times;</button>'
        '</div>'
    )


CTA_VIEW_SCRIPT = """<script>
(function () {
  function dismissSticky() {
    try { sessionStorage.setItem('gakuchika_sticky_dismissed', '1'); } catch (e) {}
    var bar = document.getElementById('sticky-cta');
    if (bar) { bar.style.display = 'none'; }
  }
  try {
    if (sessionStorage.getItem('gakuchika_sticky_dismissed') === '1') {
      var bar0 = document.getElementById('sticky-cta');
      if (bar0) { bar0.style.display = 'none'; }
    }
  } catch (e) {}
  var closeBtn = document.getElementById('sticky-cta-close');
  if (closeBtn) { closeBtn.addEventListener('click', dismissSticky); }
  if ('IntersectionObserver' in window) {
    var seen = new WeakSet();
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting && !seen.has(entry.target)) {
          seen.add(entry.target);
          var el = entry.target;
          window.gtag && gtag('event', 'cta_view', { cta: el.dataset.cta, position: el.dataset.position || el.dataset.ctaLocation, page_type: document.body.dataset.pageType });
        }
      });
    }, { threshold: 0.5 });
    document.querySelectorAll('[data-cta]').forEach(function (el) { observer.observe(el); });
  }
})();
</script>"""

_sitemap_paths: list[str] = []


# ---------------------------------------------------------------- data loading

def load_json(name, default):
    f = DATA / name
    if not f.exists():
        return default
    return json.loads(f.read_text(encoding="utf-8"))


PARSED_DIR = DATA / "results_parsed"


def load_data():
    universities = load_json("universities.json", [])
    calendar = load_json("calendar.json", [])
    results = load_json("results_pdfs.json", [])
    schedule_pdfs = load_json("schedule_pdfs.json", [])
    meta = load_json("meta.json", {"fetched_at": datetime.now(related.JST).replace(tzinfo=None).isoformat(timespec="seconds"),
                                    "sources": []})

    for r in results:
        r["has_detail"] = (PARSED_DIR / f"{r['id']}.json").exists()

    by_region: dict[str, list] = {code: [] for code in REGION_ORDER}
    for u in universities:
        by_region.setdefault(u["region"], []).append(u)
    for code in by_region:
        by_region[code].sort(key=lambda u: u["name"])

    results_by_region: dict[str, list] = {code: [] for code in REGION_ORDER}
    for r in results:
        results_by_region.setdefault(r.get("region") or "", []).append(r)
    for code in results_by_region:
        results_by_region[code].sort(key=lambda r: (r["first_detected_at"], r["filename"]), reverse=True)

    results_sorted = sorted(results, key=lambda r: (r["first_detected_at"], r["id"]), reverse=True)

    return {
        "universities": universities,
        "by_region": by_region,
        "calendar": calendar,
        "results": results_sorted,
        "results_by_region": results_by_region,
        "schedule_pdfs": schedule_pdfs,
        "meta": meta,
    }


def load_articles():
    if not CONTENT.exists():
        return []
    arts = []
    for f in sorted(CONTENT.glob("*.md")):
        raw = f.read_text(encoding="utf-8")
        if raw.count("---") < 2:
            continue
        _, fm, body = raw.split("---", 2)
        a = {"slug": f.stem, "body": body.strip()}
        for line in fm.strip().splitlines():
            k, _, v = line.partition(":")
            a[k.strip()] = v.strip()
        arts.append(a)
    arts.sort(key=lambda a: (a.get("date", ""), a["slug"]), reverse=True)
    return arts


# ---------------------------------------------------------------- text helpers

def is_new(first_detected_at: str) -> bool:
    try:
        d = date.fromisoformat(first_detected_at)
    except (TypeError, ValueError):
        return False
    return (related.today_jst() - d).days <= NEW_WITHIN_DAYS


def date_jp(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    return f"{d.year}年{d.month}月{d.day}日"


def md_inline(s):
    s = escape(s, quote=False)
    s = s.replace("&lt;!-- index-lane-link --&gt;", "<!-- index-lane-link -->")
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


DIAGRAM_RE = re.compile(r"^!\[([^\]]*)\]\(diagram:([a-z0-9][a-z0-9-]*)\)$")


def svg_size(slug, article=""):
    """assets/diagrams/<slug>.svg の viewBox から (幅, 高さ) を返す。無ければビルド失敗。"""
    f = DIAGRAMS / f"{slug}.svg"
    if not f.exists():
        raise ValueError(f"図 diagram:{slug} が見つかりません（{f}）記事: {article or '(不明)'}")
    head = f.read_text(encoding="utf-8")[:2000]
    m = re.search(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)\s*"', head)
    if not m:
        return None
    fmt = lambda v: str(int(float(v))) if float(v) == int(float(v)) else v
    return fmt(m.group(1)), fmt(m.group(2))


def diagram_figure(caption, slug, rel, article=""):
    size = svg_size(slug, article)
    wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
    cap = escape(caption)
    return (f'<figure class="diagram"><img src="{rel}assets/diagrams/{slug}.svg" alt="{cap}" '
            f'loading="lazy"{wh}><figcaption>{cap}</figcaption></figure>')


def load_glossary_terms():
    """data/glossary.json の terms。ファイルが無ければ None（機能オフ）。"""
    if not GLOSSARY_FILE.exists():
        return None
    return json.loads(GLOSSARY_FILE.read_text(encoding="utf-8")).get("terms", [])


_TAG_RE = re.compile(r"<[^>]*>")
_VOID = {"img", "br", "hr", "input", "meta", "link", "wbr"}
_SKIP_ANCESTORS = {"h1", "h2", "h3", "h4", "h5", "h6", "a", "th", "svg", "script", "style", "button"}
_TEXT_ANCESTORS = {"p", "li", "td", "figcaption"}
_KATA = re.compile(r"[ァ-ヺーヽヾ]")  # 中黒「・」や「゠」は区切りなので含めない
_ALNUM = re.compile(r"[A-Za-z0-9]")


def _edge_ok(text, start, end):
    """カタカナ/英数字の語は、前後が同種の文字なら別の語の一部とみなしてマッチさせない。"""
    first, last = text[start], text[end - 1]
    prev = text[start - 1] if start > 0 else ""
    nxt = text[end] if end < len(text) else ""
    for ch, nb in ((first, prev), (last, nxt)):
        if not nb:
            continue
        if _KATA.match(ch) and _KATA.match(nb):
            return False
        if _ALNUM.match(ch) and _ALNUM.match(nb):
            return False
    return True


def _term_span(t, article="", link=False):
    tip = escape(t["short"], quote=False)
    img = ""
    if t.get("diagram"):
        size = svg_size(t["diagram"], article or f'glossary:{t["id"]}')
        wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
        img = (f'<img src="{{rel}}assets/diagrams/{t["diagram"]}.svg" alt="" loading="lazy"{wh}>')
    more = (f'<a class="term-more" href="{{rel}}glossary/#term-{escape(t["id"])}">用語辞典で見る</a>'
            if link else "")
    return (f'<span class="term" tabindex="0" role="button" aria-expanded="false" data-term="{escape(t["id"])}">'
            f'{{text}}<span class="term-tip" role="tooltip">{tip}{img}{more}</span></span>')


def apply_glossary(html, terms, rel="", max_terms=GLOSSARY_MAX_PER_ARTICLE, article="", glossary_link=False):
    """本文HTML中、各用語の最初の出現1か所だけを .term で包む。"""
    if not terms:
        return html
    by_form = {}
    for t in terms:
        for form in [t["term"], *t.get("aliases", [])]:
            by_form.setdefault(escape(form, quote=False), t)
    forms = sorted(by_form, key=len, reverse=True)
    pat = re.compile("|".join(re.escape(f) for f in forms))
    used, stack, out, pos = set(), [], [], 0

    def convert(text):
        res, last = [], 0
        for m in pat.finditer(text):
            t = by_form[m.group(0)]
            if t["id"] in used or len(used) >= max_terms or not _edge_ok(text, m.start(), m.end()):
                continue
            used.add(t["id"])
            span = _term_span(t, article, glossary_link).replace("{rel}", rel)
            res.append(text[last:m.start()])
            res.append(span.replace("{text}", m.group(0)))
            last = m.end()
        res.append(text[last:])
        return "".join(res)

    for m in _TAG_RE.finditer(html):
        text = html[pos:m.start()]
        if text:
            ok = any(x in _TEXT_ANCESTORS for x in stack) and not any(x in _SKIP_ANCESTORS for x in stack)
            out.append(convert(text) if ok else text)
        tag = m.group(0)
        out.append(tag)
        pos = m.end()
        tm = re.match(r"<(/?)([A-Za-z][A-Za-z0-9]*)", tag)
        if tm:
            name = tm.group(2).lower()
            if tm.group(1):
                if name in stack:
                    while stack and stack.pop() != name:
                        pass
            elif name not in _VOID and not tag.endswith("/>"):
                stack.append(name)
    out.append(html[pos:])
    return "".join(out)


def md_to_html(md, rel="", article=""):
    out, para = [], []
    in_ul = in_ol = in_table = False

    def close_blocks():
        nonlocal in_ul, in_ol, in_table
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False

    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + md_inline(" ".join(para)) + "</p>")
            para = []

    for line in md.splitlines():
        s = line.strip()
        dm = DIAGRAM_RE.match(s)
        if dm:
            flush_para(); close_blocks()
            out.append(diagram_figure(dm.group(1), dm.group(2), rel, article))
            continue
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            flush_para()
            if in_ul or in_ol:
                close_blocks()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r"[-: ]+", c) for c in cells):
                continue
            if not in_table:
                out.append('<div class="tbl"><table><thead><tr>'
                           + "".join(f"<th>{md_inline(c)}</th>" for c in cells)
                           + "</tr></thead><tbody>")
                in_table = True
            else:
                out.append("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False
        if not s:
            flush_para()
            close_blocks()
        elif s.startswith("### "):
            flush_para(); close_blocks()
            out.append(f"<h3>{md_inline(s[4:])}</h3>")
        elif s.startswith("## "):
            flush_para(); close_blocks()
            out.append(f"<h2>{md_inline(s[3:])}</h2>")
        elif s.startswith("- "):
            flush_para()
            if not in_ul:
                close_blocks()
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{md_inline(s[2:])}</li>")
        elif re.match(r"^\d+\.\s", s):
            flush_para()
            if not in_ol:
                close_blocks()
                out.append("<ol>")
                in_ol = True
            item = re.sub(r"^\d+\.\s", "", s)
            out.append(f"<li>{md_inline(item)}</li>")
        else:
            para.append(s)
    flush_para()
    close_blocks()
    return "\n".join(out)


# ---------------------------------------------------------------- page shell

def contact_feature_cta(rel):
    """チーム・大学ページ向け: 部の紹介記事（無料）の依頼導線。location=team-feature で計測。"""
    return ('<p class="contact-cta">この部の関係者の方へ：部の紹介記事を無料で作成します。'
            f'<a href="{rel}contact/index.html?type=feature" data-cta="contact_click" data-cta-location="team-feature" '
            + _gtag_onclick("contact_click", "contact_team-feature", location="team-feature") + '>依頼する →</a></p>')


def contact_cta(rel, location):
    """データページ末尾の問い合わせ案内（自サイト内リンクのためPR表記なし）。
    location: standings|schedule|match|team|result。クリックはGA4 contact_clickで計測。"""
    return ('<p class="contact-cta">掲載内容の誤りや、試合・チームに関する情報提供は編集部までお知らせください。'
            f'<a href="{rel}contact/index.html" data-cta="contact_click" data-cta-location="{location}" '
            + _gtag_onclick("contact_click", f"contact_{location}", location=location) + '>編集部に連絡する →</a></p>')


NAV_ITEMS = [
    ("calendar/index.html", "大会・日程"),
    ("results/index.html", "結果"),
    ("regions/index.html", "水域"),
    ("articles/index.html", "読みもの"),
    ("archive/index.html", "データベース"),
    ("index.html#support", "部活の協賛"),
    ("my-team/index.html", "マイチーム →"),
    ("contact/index.html", "お問い合わせ"),
]


def page(rel, title, body, meta, *, path="", desc="", extra_head="", og_type="website",
         subnav="", sitemap=True, sticky="", page_type="other"):
    if sitemap:
        _sitemap_paths.append(path)
    else:
        extra_head = '<meta name="robots" content="noindex, nofollow">\n' + extra_head
    desc = desc or "大学ヨット部の加盟大学ディレクトリ・大会カレンダー・成績PDFリンクをまとめる情報メディア。"
    url = SITE_BASE + path
    og_image = ""
    if (ASSETS / "ogp.png").exists():
        og_image = (f'<meta property="og:image" content="{SITE_BASE}assets/ogp.png">\n'
                    '<meta name="twitter:card" content="summary_large_image">\n')
    ga = ""
    if GA_MEASUREMENT_ID:
        ga = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>'
              '<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}'
              f"gtag('js',new Date());gtag('config','{GA_MEASUREMENT_ID}');</script>")
    gsc = (f'<meta name="google-site-verification" content="{GSC_VERIFICATION}">\n'
           if GSC_VERIFICATION else "")
    nav = "".join(f'<a href="{rel}{href}">{label}</a>' for href, label in NAV_ITEMS)
    if "sources" in meta:
        src_html = " / ".join(
            f'<a href="{escape(s["url"])}">{escape(s["label"])}</a>' for s in meta["sources"])
    else:
        src_html = ""
    body_class = ' class="has-sticky-cta"' if sticky else ""
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{gsc}<title>{escape(title)}</title>
<meta name="description" content="{escape(desc)}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(desc)}">
<meta property="og:type" content="{og_type}">
<meta property="og:url" content="{escape(url)}">
<meta property="og:site_name" content="ヨットマニア">
{og_image}<link rel="icon" href="{rel}assets/favicon.svg" type="image/svg+xml">
<link rel="canonical" href="{escape(url)}">
{extra_head}{ga}
<link rel="stylesheet" href="{rel}style.css">
<link rel="stylesheet" href="{rel}assets/experience.css">
<script defer src="{rel}assets/experience.js"></script>
</head>
<body{body_class} data-page-type="{page_type}">
<a class="skip-link" href="#main-content">本文へ移動</a>
<header class="site-header">
  <div class="header-inner">
    <a class="brand" href="{rel}index.html"><span class="brand-tick"></span>ヨットマニア<span class="brand-sub">JAPAN COLLEGE YACHT</span></a>
    <nav class="global-nav">{nav}</nav>
  </div>
</header>
{subnav}
<main id="main-content">
{body}
</main>
<footer class="site-footer">
  <div class="footer-inner">
    <p class="footer-brand">ヨットマニア</p>
    <nav class="footer-nav">{nav}</nav>
    <p><a href="{rel}contact/index.html">お問い合わせ・情報の訂正</a></p>
    <p>データ出典: {src_html}
    （情報更新日: {escape(meta['fetched_at'][:10])}）</p>
    <p>ヨットマニアは大学ヨット部の情報メディアです。大会成績は公式PDFの表構造を元に掲載しており、
    レイアウトの都合で表として読み取れなかった分はPDFへのリンクのみを掲載しています。
    確定情報は必ず各成績PDFおよび各連盟公式の発表をご確認ください。</p>
    <p>運営：株式会社PieceTimes</p>
  </div>
</footer>
{sticky}
{CTA_VIEW_SCRIPT}
</body>
</html>"""


def write_page(path, html):
    out = SITE / path / "index.html" if path else SITE / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- components

def univ_link(u, rel):
    return f'<a href="{rel}universities/{u["slug"]}/index.html">{escape(u["name"])}</a>'


def region_link(code, rel):
    r = REGIONS[code]
    return f'<a href="{rel}regions/{code}/index.html">{escape(r["name"])}水域</a>'


def pdf_row(p, rel, show_region=False):
    badge = '<span class="new-badge">NEW</span> ' if is_new(p["first_detected_at"]) else ""
    region_cell = (f'<td><span class="cat">{escape(REGIONS.get(p["region"], {}).get("name", p.get("region_label", "")))}</span></td>'
                   if show_region else "")
    if p.get("has_detail"):
        link = (f'<a href="{rel}results/{p["id"]}/index.html">{escape(p["filename"])}</a> '
                f'<a class="note" href="{escape(p["url"])}" target="_blank" rel="noopener">(元のPDF)</a>')
    else:
        link = f'<a href="{escape(p["url"])}" target="_blank" rel="noopener">{escape(p["filename"])}</a>'
    return (f'<tr><td>{badge}{link}</td>{region_cell}'
            f'<td><span class="cat cat-alt">{escape(p["class"])}</span></td>'
            f'<td class="note">{escape(p["year_label"])}</td>'
            f'<td class="note">{escape(date_jp(p["first_detected_at"]))}</td></tr>')


def pdf_table(rows, show_region=False):
    region_th = "<th>水域</th>" if show_region else ""
    return (f'<div class="tbl"><table><thead><tr><th>成績PDF</th>{region_th}<th>クラス</th>'
            '<th>年度</th><th>検知日</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def render_boat_table(parsed):
    """tier=boat（艇ごとの個人戦形式）の結果テーブル。"""
    heads = ["艇順位", "Sail#", "大学名", "艇長", "クルー"] + parsed.get("race_labels", []) \
        + ["合計", "得点", "順位", "団体得点", "団体順位"]
    thead = "".join(f"<th>{escape(h)}</th>" for h in heads)
    rows = []
    for b in parsed["boats"]:
        cells = ([b["rank"], b["sail_no"], b["university"], b["skipper"], b["crew"]]
                 + b["races"] + [b["total"], b["boat_score"], b["boat_rank"], b["team_score"], b["team_rank"]])
        rows.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>")
    return f'<div class="tbl"><table><thead><tr>{thead}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def render_summary_table(parsed):
    """tier=summary（大学ごとの最終得点・順位のみ）の結果テーブル。"""
    thead = (f'<th>{escape(parsed["rank_label"])}</th><th>大学名</th><th>Sail#/No</th>'
             f'<th>{escape(parsed["score_label"])}</th>')
    rows = []
    for r in parsed["rows"]:
        cells = [r["rank"], r["name"], r["sail_no"], r["score"]]
        rows.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>")
    return f'<div class="tbl"><table><thead><tr>{thead}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def render_extra_table(rows):
    """レース日・天候・レースオフィサー等の補助テーブル（見出し行なしでそのまま表示）。"""
    body = "".join("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="tbl"><table><tbody>{body}</tbody></table></div>'


def calendar_row(e, rel, show_region=True):
    date_cell = escape(e["date_text"]) if e["date_text"] else '<span class="note">日程は大会情報ページを参照</span>'
    region_cell = ""
    if show_region:
        region_cell = (f'<td>{region_link(e["region"], rel)}</td>' if e.get("region")
                       else '<td><span class="note">全国</span></td>')
    return (f'<tr><td>{date_cell}</td>{region_cell}'
            f'<td><a href="{escape(e["source_url"])}" target="_blank" rel="noopener">{escape(e["event"])}</a></td></tr>')


def calendar_table(rows, show_region=True):
    region_th = "<th>水域</th>" if show_region else ""
    return (f'<div class="tbl"><table><thead><tr><th>日程</th>{region_th}<th>大会</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def article_card(a, rel):
    return (f'<div class="digest-card"><p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
            f' <span class="note">{escape(a["date"])}</span></p>'
            f'<h3><a href="{rel}articles/{a["slug"]}/index.html">{escape(a["title"])}</a></h3>'
            f'<p class="note">{escape(a["description"])}</p></div>')


def gakuchika_data_band(kind):
    """データページ（トップ・水域・成績・カレンダー）の学生向け帯。1ページに1つ、主データの直後に置く。
    kind: home / league / standings / archive / schedule / match。クリックは cv_gakuchika_click（position=data_<kind>）。"""
    heading = f"{SPORT_NAME}部の学生の方へ"
    sub = "入力は1分。送信後、その場でダウンロードできます。"
    label = f"{SPORT_NAME}部のガクチカ、書き方テンプレ＆例文集（無料PDF）を受け取る"
    return (f'<section class="shukatsu-cta-band data-cta-band" data-cta="cv_gakuchika_click" data-position="data_{kind}">'
            '<span class="pr-tag-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(GAKUCHIKA_DATA_URL)}" target="_blank" rel="noopener sponsored" '
            + _gtag_onclick("cv_gakuchika_click", f"data_{kind}") + f'>{escape(label)} →</a></section>')


def related_scope(code):
    """水域 code のページに出す関連記事の絞り込み条件（別水域の記事を出さない）。"""
    return [(REGIONS[code]["name"], [REGIONS[c]["name"] for c in REGION_ORDER if c != code])]


def related_block(kind, label, articles, R, page_html, *, code=None, terms=()):
    """データページ末尾の「関連する読みもの」。ページにすでにある記事リンクは重複させない。
    code: 対象の水域（その水域の結果記事を1本目に、別水域の記事を除外する）。"""
    picks = related.for_data_page(kind, label, articles, 4, news_key=REGION_NEWS_KEY.get(code),
                                  scope=related_scope(code) if code else (), terms=terms,
                                  exclude=related.linked_slugs(page_html))
    if not picks:
        return ""
    cards = "".join(article_card(a, R) for a in picks)
    return ('<section class="related-reads"><h2>関連する読みもの</h2>'
            f'<div class="digest">{cards}</div>'
            f'<p class="more"><a href="{R}articles/index.html">読みもの一覧へ →</a></p></section>')


# ---------------------------------------------------------------- portal

def build_portal(data, articles):
    rel = ""
    meta = data["meta"]
    univ_count = len(data["universities"])
    pdf_count = len(data["results"])
    new_pdfs = [p for p in data["results"] if is_new(p["first_detected_at"])][:15]
    region_names = "・".join(REGIONS[c]["name"] for c in REGION_ORDER)

    body = ('<div class="hero">'
            '<img class="hero-img" src="assets/hero.jpg" alt="" width="1440" height="810">'
            '<div class="hero-text">'
            '<p class="hero-kicker">全国9水域の大学ヨット</p>'
            '<h1>大学ヨット部の加盟大学・大会カレンダー・成績PDFをまとめて探せる</h1>'
            f'<p class="hero-sub">加盟大学{univ_count}校・成績PDFリンク{pdf_count}件を毎日巡回・検知　|　'
            f'最終更新 {escape(meta["fetched_at"][:10])}</p>'
            '</div></div>')

    body += ('<section><h2>新着成績PDF</h2>'
             '<p class="lead">全日本学生ヨット連盟の水域大会成績ページで新しく公開された成績PDFへの'
             'リンクをまとめています。表として読み取れた分はページ内で艇順位・大学名・得点を確認できます。</p>')
    if new_pdfs:
        body += pdf_table("".join(pdf_row(p, rel, show_region=True) for p in new_pdfs), show_region=True)
    else:
        body += '<p class="note">直近の新着はありません。</p>'
    body += '<p class="more"><a class="cta" href="results/index.html">成績PDFリンク一覧をすべて見る →</a></p></section>'

    body += '<section><h2>直近の大会カレンダー</h2>'
    cal = data["calendar"][:12]
    if cal:
        body += calendar_table("".join(calendar_row(e, rel) for e in cal))
    else:
        body += '<p class="note">現在表示できる大会日程はありません。近畿北陸学生ヨット連盟の年間予定と全国大会情報のページは'
        body += '<a href="calendar/index.html">大会カレンダー</a>からご確認いただけます。</p>'
    body += '<p class="more"><a class="cta" href="calendar/index.html">大会カレンダーをすべて見る →</a></p></section>'

    body += f'<section><h2>水域から探す</h2><p class="lead">{escape(region_names)}の9水域。</p><div class="digest">'
    for code in REGION_ORDER:
        r = REGIONS[code]
        n_univ = len(data["by_region"].get(code, []))
        n_pdf = len(data["results_by_region"].get(code, []))
        dir_note = f'大学ディレクトリ {n_univ}校' if r["has_directory"] else '大学ディレクトリ 未掲載'
        body += (f'<div class="digest-card"><h3><a href="regions/{code}/index.html">{escape(r["name"])}水域</a></h3>'
                 f'<p class="cat-line"><span class="cat">{escape(dir_note)}</span> '
                 f'<span class="cat">成績PDF {n_pdf}件</span></p></div>')
    body += '</div></section>'

    sponsor_top = tunakare_url(TUNAKARE_BASE["sponsor_top"], "sponsor")
    listing_url = tunakare_url(TUNAKARE_BASE["listing_lp"], "listing")
    media_url = tunakare_url(TUNAKARE_BASE["media_contact"], "media-pr")
    body += ('<section class="support"><h2>ヨットマニアと部活を応援する <span class="pr-badge">PR</span></h2>'
             '<p class="lead">体育会学生を支援するプラットフォーム「ツナカレ」への接続導線です。</p>'
             '<div class="support-cards">'
             '<div class="digest-card"><h3>部活を応援する</h3>'
             '<p class="note">協賛・応援ができる部活を探せます。</p>'
             f'<p>{tunakare_link(sponsor_top, "応援できる部活を探す →", "cv_sponsor_click", position="support_card_sponsor")}</p></div>'
             '<div class="digest-card"><h3>無料で掲載する</h3>'
             '<p class="note">部活の関係者の方へ。協賛募集ページを無料で掲載できます。</p>'
             f'<p>{tunakare_link(listing_url, "協賛募集を掲載する →", "cv_listing_click", cls="cta cta-alt", position="support_card_listing")}</p></div>'
             '<div class="digest-card"><h3>取材募集</h3>'
             '<p class="note">取材してほしい部活を募集しています。</p>'
             f'<p>{tunakare_link(media_url, "取材を依頼する →", "cv_media_pr_click", cls="cta cta-alt", position="support_card_media")}</p></div>'
             '</div></section>')

    if articles:
        body += ('<section><h2>読みもの</h2><div class="digest">'
                 + "".join(article_card(a, rel) for a in articles[:3])
                 + '</div><p class="more"><a class="cta" href="articles/index.html">読みもの一覧へ →</a></p></section>')

    write_page("", page(rel, "ヨットマニア | 大学ヨットの加盟大学・大会カレンダー・成績PDF", body, meta,
                        path="",
                        desc=f"{region_names}の大学ヨット部の加盟大学ディレクトリ・大会カレンダー・"
                             "成績PDFリンクを毎日更新。"))


# ---------------------------------------------------------------- regions

def build_regions_index(data):
    rel = "../"
    meta = data["meta"]
    body = ('<h1>水域一覧</h1>'
            '<p class="lead">日本の大学ヨットは全国9水域の学生連盟が大会を運営しています。'
            '大学ディレクトリを公式サイト（HTML）から取得できた水域は関東・近畿北陸の2水域です。'
            'それ以外の水域は、全日本学生ヨット連盟の水域大会成績ページから取得した大会結果リンクのみを掲載しています。</p>')
    cards = ""
    for code in REGION_ORDER:
        r = REGIONS[code]
        n_univ = len(data["by_region"].get(code, []))
        n_pdf = len(data["results_by_region"].get(code, []))
        dir_note = f'大学ディレクトリ {n_univ}校' if r["has_directory"] else '大学ディレクトリ 未掲載'
        cards += (f'<div class="digest-card"><h3><a href="{rel}regions/{code}/index.html">{escape(r["name"])}水域</a></h3>'
                  f'<p class="note">{escape(r["federation"])}</p>'
                  f'<p class="cat-line"><span class="cat">{escape(dir_note)}</span> '
                  f'<span class="cat">成績PDF {n_pdf}件</span></p></div>')
    body += f'<div class="digest">{cards}</div>'
    write_page("regions", page(rel, "水域一覧 | ヨットマニア", body, meta,
                               path="regions/", desc="全国9水域の大学ヨット連盟一覧。大学ディレクトリと大会結果リンク。"))


def build_region(code, data, articles=None):
    r = REGIONS[code]
    region_article = next((a for a in (articles or [])
                           if a["slug"] == f"region-season-{code}-2025"), None)
    meta = data["meta"]
    rel = R = L = "../../"
    univs = data["by_region"].get(code, [])
    pdfs = data["results_by_region"].get(code, [])
    cal = [e for e in data["calendar"] if e.get("region") == code]

    body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
            f'<a href="{R}regions/index.html">水域一覧</a> › {escape(r["name"])}水域</p>')
    body += f'<h1>{escape(r["name"])}水域の大学ヨット</h1>'
    body += (f'<p class="lead">運営連盟: '
             + (f'<a href="{escape(r["federation_url"])}" target="_blank" rel="noopener">{escape(r["federation"])}</a>'
                if r["federation_url"] else escape(r["federation"]))
             + '</p>')
    if r["note"]:
        body += f'<p class="note">{escape(r["note"])}</p>'

    if r["has_directory"] and univs:
        body += f'<section><h2>加盟大学ディレクトリ（{len(univs)}校）</h2><ul class="team-list">'
        body += "".join(f'<li>{univ_link(u, L)}</li>' for u in univs)
        body += '</ul></section>'
    else:
        body += ('<section><h2>加盟大学ディレクトリ</h2>'
                 '<p class="note">この水域の加盟大学一覧はまだ掲載できていません'
                 '（公式サイトの大学一覧ページが見つからない、または全日本学連の加盟校名簿がPDF・Excel形式でしか'
                 '配布されていないためです）。掲載できる水域は今後増やしていく予定です。大会成績PDFは全水域で掲載しています。</p></section>')

    if cal:
        body += '<section><h2>大会カレンダー</h2>' + calendar_table("".join(calendar_row(e, L, show_region=False) for e in cal), show_region=False) + '</section>'

    body += '<section><h2>大会成績PDFリンク</h2>'
    if pdfs:
        body += ('<p class="note">全日本学生ヨット連盟の水域大会成績ページに掲載されている成績PDFです。'
                 '表として読み取れた分はページ内で結果を確認できます。</p>')
        body += pdf_table("".join(pdf_row(p, L) for p in pdfs))
    else:
        body += '<p class="note">この水域の成績PDFはまだ検知されていません。</p>'
    body += '</section>'
    body += gakuchika_data_band("league")

    if region_article:
        # index-lane-link: 水域まとめ記事への内部リンク
        body += ('<section><h2>シーズン成績まとめ</h2>'
                 f'<p><!-- index-lane-link --><a href="{L}articles/{region_article["slug"]}/index.html">'
                 f'{escape(region_article["title"])}</a>で、予選・決勝の上位校と大学別成績まとめへの案内を読めます。</p></section>')

    body += related_block("league", r["name"], articles or [], R, body, code=code)
    body += build_sponsor_block(heading=f'{r["name"]}水域の部活を応援する')

    title = f'{r["name"]}水域の大学ヨット 加盟大学・大会成績 | ヨットマニア'
    write_page(f"regions/{code}",
               page(rel, title, body, meta,
                    path=f"regions/{code}/",
                    desc=f'{r["name"]}水域の大学ヨット部。加盟大学ディレクトリと大会成績PDFリンクをまとめています。',
                    page_type="league"))


# ---------------------------------------------------------------- universities

def build_universities(data, articles=None):
    meta = data["meta"]
    article_by_slug = {a["slug"]: a for a in (articles or [])}
    rel, R = "../../", "../../"
    for u in data["universities"]:
        code = u["region"]
        r = REGIONS[code]
        pdfs = data["results_by_region"].get(code, [])
        body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
                f'<a href="{R}regions/{code}/index.html">{escape(r["name"])}水域</a> › {escape(u["name"])}</p>')
        body += f'<h1>{escape(u["name"])}</h1>'
        if u.get("name_en"):
            body += f'<p class="lead">{escape(u["name_en"])} ／ {escape(r["name"])}水域（{escape(r["federation"])}）</p>'
        else:
            body += f'<p class="lead">{escape(r["name"])}水域（{escape(r["federation"])}）</p>'

        if u.get("classes") or u.get("harbor"):
            body += '<section><h2>基本情報</h2><div class="stat-row">'
            if u.get("classes"):
                body += f'<div class="stat"><span class="num">{escape(u["classes"])}</span>出場クラス</div>'
            if u.get("harbor"):
                body += f'<div class="stat"><span class="num">{escape(u["harbor"])}</span>練習拠点</div>'
            body += '</div></section>'

        if u.get("url"):
            body += (f'<section><h2>公式サイト</h2><p><a class="cta" href="{escape(u["url"])}" '
                     f'target="_blank" rel="noopener">{escape(u["name"])} 公式サイトへ →</a></p></section>')

        body += ('<section><h2>大会成績</h2>'
                 '<p class="note">大学名で掲載済みの成績表を検索できます。表記の違いなどで見つからない場合は、水域の資料もご確認ください。</p>'
                 f'<p><a class="cta" href="{R}results/?q={quote(u["name"])}">{escape(u["name"])}の掲載成績を探す →</a> '
                 f'<a class="text-link" href="{R}my-team/?q={quote(u["name"])}">マイチームに追加する →</a></p>')
        if pdfs:
            body += pdf_table("".join(pdf_row(p, R) for p in pdfs[:10]))
            body += (f'<p class="more"><a href="{R}regions/{code}/index.html">'
                     f'{escape(r["name"])}水域の成績PDF一覧へ →</a></p>')
        body += '</section>'

        # 大学別成績まとめ記事への内部リンク（index-lane-link: クロール需要の補強）
        ua = article_by_slug.get(f"univ-results-{u['slug']}-2025")
        if ua:
            body += ('<section><h2>大学別の成績まとめ</h2>'
                     f'<p><!-- index-lane-link --><a href="{R}articles/{ua["slug"]}/index.html">'
                     f'{escape(ua["title"])}</a>で、2025年度の予選・決勝の順位を確認できます。</p></section>')

        body += related_block("team", u["name"], articles or [], R, body, code=code)
        body += contact_cta(R, "team")
        body += contact_feature_cta(R)
        body += build_sponsor_block()
        body += shukatsu_cta_band("shukatsu_cta_band_team")

        write_page(f"universities/{u['slug']}",
                   page(rel, f'{u["name"]} ヨット部 | ヨットマニア', body, meta,
                        path=f"universities/{u['slug']}/",
                        desc=f'{u["name"]}ヨット部。{r["name"]}水域所属。大会成績PDFリンクへの導線。',
                        sticky=sticky_bar(), page_type="team"))


# ---------------------------------------------------------------- calendar / results (全件)

def build_calendar_page(data):
    rel = "../"
    meta = data["meta"]
    body = ('<h1>大会カレンダー</h1>'
            '<p class="lead">近畿北陸学生ヨット連盟の年間予定と、全日本学生ヨット選手権・個人選手権・'
            '女子選手権の最新の大会情報ページへのリンクです。日付は各連盟の発表表記のまま掲載しています。</p>')
    if data["calendar"]:
        body += calendar_table("".join(calendar_row(e, rel) for e in data["calendar"]))
    else:
        body += '<p class="note">現在表示できる大会日程はありません。</p>'
    if data["schedule_pdfs"]:
        body += '<section><h2>全国水域別スケジュール（PDF）</h2><ul>'
        for p in data["schedule_pdfs"]:
            body += f'<li><a href="{escape(p["url"])}" target="_blank" rel="noopener">{escape(p["filename"])}</a></li>'
        body += '</ul></section>'
    write_page("calendar", page(rel, "大会カレンダー | ヨットマニア", body, meta,
                                path="calendar/", desc="大学ヨットの大会日程をまとめたカレンダー。"))


def build_results_page(data):
    rel = "../"
    meta = data["meta"]
    pdf_count = len(data["results"])
    body = ('<h1>成績PDFリンク一覧</h1>'
            '<p class="lead">全日本学生ヨット連盟の水域大会成績ページに掲載されている、'
            f'成績PDF{pdf_count}件です。表として読み取れた分はページ内で艇順位・大学名・得点を確認できます。'
            'レイアウトの都合で読み取れなかった分はPDFへの直リンクのみを掲載しています。</p>')
    for code in REGION_ORDER:
        pdfs = data["results_by_region"].get(code, [])
        if not pdfs:
            continue
        r = REGIONS[code]
        body += f'<section><h2>{escape(r["name"])}水域（{len(pdfs)}件）</h2>'
        body += pdf_table("".join(pdf_row(p, rel) for p in pdfs))
        body += '</section>'
    write_page("results", page(rel, "成績PDFリンク一覧 | ヨットマニア", body, meta,
                               path="results/", desc="大学ヨットの大会成績PDFへのリンク一覧。水域別に毎日更新。"))


def build_result_detail(p, data, articles=None):
    """成績PDFの表構造の解析に成功した分のページ内結果表示（site/results/<id>/）。"""
    rel = "../../"
    meta = data["meta"]
    parsed = json.loads((PARSED_DIR / f"{p['id']}.json").read_text(encoding="utf-8"))
    region_name = REGIONS.get(p["region"], {}).get("name", p.get("region_label", ""))

    body = (f'<p class="breadcrumb"><a href="{rel}index.html">トップ</a> › '
            f'<a href="{rel}results/index.html">成績PDFリンク一覧</a> › {escape(p["filename"])}</p>')
    body += f'<h1>{escape(p["filename"])}</h1>'
    body += (f'<p class="lead">{escape(p.get("region_label", region_name))} ／ {escape(p["class"])} ／ '
             f'{escape(p["year_label"])}（出典: {escape(p["source"])}）</p>')
    body += (f'<p class="note">検知日: {escape(date_jp(p["first_detected_at"]))} ／ '
             f'<a href="{escape(p["url"])}" target="_blank" rel="noopener">元のPDFを見る →</a></p>')

    if parsed["tier"] == "boat":
        body += '<section><h2>大会結果</h2>' + render_boat_table(parsed) + '</section>'
        extras = parsed.get("extra_tables") or []
        if extras:
            body += '<section><h2>レース情報</h2>'
            body += "".join(render_extra_table(t) for t in extras)
            body += '</section>'
    else:
        body += ('<section><h2>大会結果（大学別）</h2>'
                 '<p class="note">レースごとの内訳までは表として読み取れなかったため、'
                 '大学ごとの最終得点・順位のみを掲載しています。詳細は元のPDFをご確認ください。</p>')
        body += render_summary_table(parsed) + '</section>'

    body += gakuchika_data_band("match")
    body += related_block("match", region_name, articles or [], rel, body, code=p["region"], terms=[p["class"]])
    body += contact_cta(rel, "match")
    body += build_sponsor_block(heading=f'{region_name}水域の部活を応援する')

    write_page(f"results/{p['id']}",
               page(rel, f'{p["filename"]} 大会結果 | ヨットマニア', body, meta,
                    path=f"results/{p['id']}/",
                    desc=f'{p["filename"]}（{p["class"]}・{p["year_label"]}）の大会結果ページ。',
                    page_type="match"))


# ---------------------------------------------------------------- global pages

def build_articles(articles, meta):
    if not articles:
        return
    rel = "../"
    cards = "".join(article_card(a, rel) for a in articles)
    body = ('<h1>読みもの</h1>'
            '<p class="lead">大学ヨットの現場で使える知見をまとめています。</p>'
            f'<div class="digest">{cards}</div>')
    write_page("articles",
               page(rel, "読みもの | ヨットマニア", body, meta,
                    path="articles/", desc="大学ヨットに関する記事一覧。", page_type="article_index"))
    rel = "../../"
    glossary_terms = load_glossary_terms()
    for a in articles:
        others = related.pick(a, articles, n=6)
        related_html = "".join(
            f'<li><a href="../{x["slug"]}/index.html">{escape(x["title"])}</a></li>'
            for x in others)
        body = (f'<p class="breadcrumb"><a href="{rel}index.html">トップ</a> › '
                f'<a href="{rel}articles/index.html">読みもの</a> › {escape(a["category"])}</p>')
        body += (f'<p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
                 f' <span class="note">{escape(a["date"])}</span></p>')
        body += f'<h1>{escape(a["title"])}</h1>'
        if a.get("level") == "入門":
            body += '<p class="level-badge">はじめての方向け</p>'
        art_html = md_to_html(a["body"], rel, a["slug"])
        if glossary_terms and a.get("glossary", "").lower() != "off":
            art_html = apply_glossary(art_html, glossary_terms, rel, article=a["slug"])
        body += f'<div class="article">{art_html}</div>'
        if 'class="term"' in art_html:
            body += TERM_TIP_SCRIPT
        body += cta_band(a.get("cta"), a.get("category"))
        body += shukatsu_banner(rel, banner_kind(a.get("category")))
        if related_html:
            body += f'<section><h2>あわせて読む</h2><ul>{related_html}</ul></section>'
        jsonld = postprocess.article_jsonld(
            a, site_name="ヨットマニア", site_url=SITE_BASE, canonical=f'{SITE_BASE}articles/{a["slug"]}/',
            image=f"{SITE_BASE}assets/ogp.png" if (ASSETS / "ogp.png").exists() else None)
        write_page(f"articles/{a['slug']}",
                   page(rel, f'{a["title"]} | ヨットマニア', body, meta,
                        path=f'articles/{a["slug"]}/', desc=a.get("description", ""), og_type="article",
                        extra_head=jsonld + "\n", sticky=sticky_bar(), page_type="article"))


# ---------------------------------------------------------------- contact

CONTACT_FORM_HTML = """<noscript><p class="form-message">このフォームのご利用にはJavaScriptの有効化が必要です。</p></noscript>
<form id="contact-form" class="contact-form">
  <div class="form-row">
    <label for="cf-name">お名前<span class="req">必須</span></label>
    <input type="text" id="cf-name" name="name" required autocomplete="name">
  </div>
  <div class="form-row">
    <label for="cf-affiliation">ご所属</label>
    <input type="text" id="cf-affiliation" name="affiliation" autocomplete="organization">
  </div>
  <div class="form-row">
    <label for="cf-email">メールアドレス<span class="req">必須</span></label>
    <input type="email" id="cf-email" name="email" required autocomplete="email">
  </div>
  <div class="form-row">
    <label for="cf-type">種別<span class="req">必須</span></label>
    <select id="cf-type" name="type" required>
      <option value="">選択してください</option>
      <option value="取材・情報提供">取材・情報提供</option>
      <option value="掲載・広告のご相談">掲載・広告のご相談</option>
      <option value="その他">その他</option>
    </select>
  </div>
  <div class="form-row">
    <label for="cf-body">内容<span class="req">必須</span></label>
    <textarea id="cf-body" name="body" rows="7" required></textarea>
  </div>
  <div class="hp-field" aria-hidden="true">
    <label for="cf-website">ウェブサイト</label>
    <input type="text" id="cf-website" name="website" tabindex="-1" autocomplete="off">
  </div>
  <button type="submit" id="cf-submit" class="cta">送信する</button>
</form>
<p id="cf-message" class="form-message" role="status" aria-live="polite"></p>"""

CONTACT_OFFER_HTML = """<div class="contact-offer">
<h2>部・チームの紹介記事を無料で作成します</h2>
<p>部員・マネージャー・OBOGの方からのご依頼を受け付けています。いただいた情報をもとに編集部が紹介記事を作成し、当サイトに掲載します。費用はかかりません。ご依頼は順次対応します。</p>
<p class="note">下のフォームで種別『取材・情報提供』を選び、大学名・部名と『紹介記事希望』とお書きください。</p>
</div>"""

CONTACT_FORM_JS = """<script>
(function () {
  var form = document.getElementById('contact-form');
  if (!form) return;
  var msg = document.getElementById('cf-message');
  var offerFeature = false;
  try { offerFeature = new URLSearchParams(window.location.search).get('type') === 'feature'; } catch (e) {}
  if (offerFeature) {
    form.type.value = '取材・情報提供';
    if (!form.body.value) { form.body.value = '【紹介記事希望】\\n大学名・部名：\\n'; }
  }
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var payload = {
      mediaKey: '__MEDIA_KEY__',
      name: form.name.value,
      affiliation: form.affiliation.value,
      email: form.email.value,
      type: form.type.value,
      body: form.body.value,
      website: form.website.value
    };
    var elements = form.elements;
    var i;
    for (i = 0; i < elements.length; i++) { elements[i].disabled = true; }
    var submitBtn = document.getElementById('cf-submit');
    var submitLabel = submitBtn ? submitBtn.textContent : '';
    if (submitBtn) { submitBtn.textContent = '送信中…'; }
    msg.textContent = '';
    msg.className = 'form-message';
    fetch('__RELAY_URL__', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return { ok: false }; });
    }).then(function (data) {
      if (data && data.ok) {
        if (typeof gtag === 'function') {
          var lead = { form: 'contact', inquiry_type: payload.type };
          if (offerFeature) { lead.offer = 'feature'; }
          gtag('event', 'generate_lead', lead);
        }
        form.style.display = 'none';
        msg.textContent = '送信しました。3営業日以内にご返信します。';
        msg.className = 'form-message form-message-ok';
      } else {
        throw new Error('failed');
      }
    }).catch(function () {
      if (typeof gtag === 'function') { gtag('event', 'contact_submit_error'); }
      msg.textContent = '送信に失敗しました。時間をおいてお試しください。';
      msg.className = 'form-message form-message-error';
      for (i = 0; i < elements.length; i++) { elements[i].disabled = false; }
      if (submitBtn) { submitBtn.textContent = submitLabel; }
    });
  });
})();
</script>"""


def build_contact(meta):
    rel = "../"
    body = ('<h1>お問い合わせ</h1>'
            '<p class="lead">取材・情報提供、掲載・広告のご相談を受け付けています。'
            '3営業日以内にメールでご返信します。</p>')
    body += CONTACT_OFFER_HTML
    body += CONTACT_FORM_HTML
    body += CONTACT_FORM_JS.replace("__MEDIA_KEY__", CONTACT_MEDIA_KEY).replace("__RELAY_URL__", CONTACT_RELAY_URL)
    write_page("contact",
               page(rel, "お問い合わせ | ヨットマニア", body, meta,
                    path="contact/",
                    desc="ヨットマニアへの取材・情報提供、掲載・広告のご相談はこちらから。"))


DASHBOARD_PATH = "dash-ym-ops"  # 非公開運用ダッシュボード（noindex・sitemap非掲載）


def build_dashboard(data, articles, meta):
    rel = "../"
    today = related.today_jst()

    body = ('<h1>運営ダッシュボード</h1>'
            f'<p class="lead">ヨットマニアの定点観測。毎朝の自動更新で最新化されます。'
            f'ビルド: {today.isoformat()} / データ取得: {escape(meta["fetched_at"][:16].replace("T", " "))}</p>')

    new_pdfs = sum(1 for p in data["results"] if is_new(p["first_detected_at"]))
    body += ('<section><h2>サイト全体</h2><div class="stat-row">'
             f'<div class="stat"><span class="num">{len(_sitemap_paths)}</span>公開ページ</div>'
             f'<div class="stat"><span class="num">{len(REGION_ORDER)}</span>水域</div>'
             f'<div class="stat"><span class="num">{len(data["universities"])}</span>加盟大学</div>'
             f'<div class="stat"><span class="num">{len(data["results"])}</span>成績PDFリンク</div>'
             f'<div class="stat"><span class="num">{new_pdfs}</span>直近{NEW_WITHIN_DAYS}日の新着</div>'
             '</div></section>')

    mfile = DATA / "metrics.json"
    if mfile.exists():
        mx = json.loads(mfile.read_text(encoding="utf-8"))
        ga = mx.get("ga", {})
        gsc = mx.get("gsc", {})
        body += (f'<section><h2>リリース後の実績（{escape(mx.get("release_date", ""))}〜）</h2>'
                 '<div class="stat-row">'
                 f'<div class="stat"><span class="num">{ga.get("total_users", "—")}</span>ユーザー</div>'
                 f'<div class="stat"><span class="num">{ga.get("total_pageviews", "—")}</span>ページビュー</div>'
                 f'<div class="stat"><span class="num">{gsc.get("total_clicks", "—")}</span>検索クリック</div>'
                 '</div>'
                 f'<p class="note">最終取得: {escape(mx.get("updated_at", ""))}</p></section>')
    else:
        body += ('<section><h2>リリース後の実績</h2>'
                 '<p class="note">GA4/Search Console 未連携。連携が完了すると数値が表示されます。</p></section>')

    rows = ""
    for code in REGION_ORDER:
        r = REGIONS[code]
        n_univ = len(data["by_region"].get(code, []))
        n_pdf = len(data["results_by_region"].get(code, []))
        rows += (f'<tr><td><a href="{rel}regions/{code}/index.html">{escape(r["name"])}水域</a></td>'
                 f'<td>{"○" if r["has_directory"] else "—"}</td><td>{n_univ}</td><td>{n_pdf}</td></tr>')
    body += ('<section><h2>水域別の状況</h2>'
             '<div class="tbl"><table><thead><tr><th>水域</th><th>ディレクトリ</th>'
             '<th>加盟大学</th><th>成績PDF</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div></section>')

    body += ('<section><h2>外部ツール（クリックで開く）</h2><ul>'
             '<li><a href="https://search.google.com/search-console">Search Console</a></li>'
             '<li><a href="https://analytics.google.com/">GA4</a></li>'
             '</ul></section>')

    write_page(DASHBOARD_PATH,
               page(rel, "運営ダッシュボード | ヨットマニア", body, meta,
                    path=f"{DASHBOARD_PATH}/", desc="運営用の内部ダッシュボード。",
                    sitemap=False))


# ---------------------------------------------------------------- misc output

def write_sitemap_and_robots(articles=(), initial_dates=None):
    """sitemap.xml を書く。lastmod は、ページの中身が変わった日（pipeline/lastmod.py の記録で決める）。"""
    paths = list(dict.fromkeys(_sitemap_paths))
    today = related.today_jst()
    fixed = {}
    for a in articles:
        d = lastmod.article_date(a, today)
        if d:
            fixed[f'articles/{a["slug"]}/'] = d
    dates, stats = lastmod.resolve_with_stats(
        SITE, paths, state_path=DATA / "lastmod.json", today=today, fixed_dates=fixed,
        initial_dates=initial_dates, baseline_url=SITE_BASE + "lastmod.json", extra_volatile=(r"\bNEW\b",))
    print(lastmod.summary_line(stats))
    urls = "".join(
        f"<url><loc>{SITE_BASE}{p}</loc><lastmod>{dates[p]}</lastmod></url>"
        for p in paths)
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + urls + "</urlset>", encoding="utf-8")
    (SITE / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {SITE_BASE}sitemap.xml\n", encoding="utf-8")


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="14" fill="#071a33"/>
<path d="M32 10 L32 40" stroke="#1e88a8" stroke-width="3"/>
<path d="M32 14 L46 38 L32 34 Z" fill="#ffffff"/>
<path d="M18 44 Q32 52 46 44 L42 50 Q32 56 22 50 Z" fill="#1e88a8"/>
</svg>
"""

TERM_TIP_SCRIPT = """<script>
(function(){
 'use strict';
 var terms=[].slice.call(document.querySelectorAll('.term')); if(!terms.length)return;
 var mobile=matchMedia('(max-width:640px)');
 function place(t){
  var tip=t.querySelector('.term-tip'); if(!tip||mobile.matches)return;
  t.style.setProperty('--term-shift','0px');
  var r=tip.getBoundingClientRect(),w=document.documentElement.clientWidth,m=8,shift=0;
  if(r.right>w-m)shift=w-m-r.right; if(r.left+shift<m)shift=m-r.left;
  t.style.setProperty('--term-shift',shift+'px');
 }
 function close(t){t.classList.remove('is-open');t.setAttribute('aria-expanded','false');}
 function closeAll(except){terms.forEach(function(t){if(t!==except)close(t);});}
 function open(t){closeAll(t);t.classList.add('is-open');t.setAttribute('aria-expanded','true');place(t);}
 function toggle(t){t.classList.contains('is-open')?close(t):open(t);}
 terms.forEach(function(t){
  t.addEventListener('click',function(e){if(e.target.closest('.term-tip'))return;toggle(t);});
  t.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();toggle(t);}});
  t.addEventListener('mouseenter',function(){place(t);});
  t.addEventListener('focus',function(){place(t);});
 });
 document.addEventListener('click',function(e){if(!e.target.closest('.term'))closeAll();});
 document.addEventListener('keydown',function(e){if(e.key==='Escape')closeAll();});
})();
</script>"""


STYLE = """
:root {
  --navy:#071a33; --navy-2:#1d3a63; --accent:#1e88a8; --accent-dark:#166a84;
  --accent-soft:#e3f2f6; --ink:#0f1f33; --sub:#5b6b7b; --line:#dfe5ec;
  --bg:#f8f8f6; --surface:#fff;
}
* { box-sizing:border-box; }
body { margin:0; font-family:"Hiragino Kaku Gothic ProN","Yu Gothic",Meiryo,sans-serif;
  color:var(--ink); background:var(--bg); line-height:1.7; }
a { color:var(--navy-2); }
a:hover { color:var(--accent-dark); }

.site-header { background:var(--surface); border-bottom:1px solid var(--line); }
.header-inner { max-width:960px; margin:0 auto; padding:.7rem 1rem .5rem;
  display:flex; flex-wrap:wrap; align-items:center; gap:.3rem 1.5rem; }
.brand { display:flex; align-items:baseline; gap:.5rem; font-weight:800;
  color:var(--navy); text-decoration:none; font-size:1.25rem; letter-spacing:.02em; }
.brand-tick { width:.55em; height:.55em; background:var(--accent);
  border-radius:2px; align-self:center; }
.brand-sub { font-size:.6rem; color:var(--accent); font-weight:700; letter-spacing:.15em;
  text-transform:uppercase; }
.global-nav { display:flex; gap:.2rem; overflow-x:auto; margin-left:auto; }
.global-nav a { color:var(--navy); text-decoration:none; font-size:.85rem; font-weight:600;
  padding:.35em .7em; border-radius:6px; white-space:nowrap;
  border-bottom:2px solid transparent; }
.global-nav a:hover { border-bottom-color:var(--accent); }

.hero { max-width:960px; margin:0 auto; padding:1.6rem 1rem 0; }
.hero-img { width:100%; height:auto; display:block; border-radius:12px; margin-bottom:1.1rem; }
.hero-text { padding-bottom:1.8rem; }
.hero-kicker { color:var(--accent); font-weight:700; font-size:.85rem;
  letter-spacing:.2em; text-transform:uppercase; margin:0 0 .4rem; }
.hero h1 { font-size:1.5rem; line-height:1.45; margin:0 0 .6rem; color:var(--navy);
  font-weight:900; }
.hero-sub { color:var(--sub); font-size:.85rem; margin:0; }

main { max-width:960px; margin:0 auto; padding:0 1rem 3rem; }
h1 { font-size:1.35rem; line-height:1.45; }
h2 { font-size:1.08rem; border-left:4px solid var(--accent); padding-left:.55em;
  margin-top:2.4em; color:var(--navy); }
h3 { font-size:.95rem; margin-top:1.6em; }

.tbl { overflow-x:auto; background:var(--surface); border:1px solid var(--line);
  border-radius:12px; box-shadow:0 1px 3px rgba(7,26,51,.06); }
table { width:100%; border-collapse:collapse; font-size:.85rem; }
th, td { border-bottom:1px solid var(--line); padding:.5em .7em; text-align:left;
  white-space:nowrap; }
tbody tr:last-child td { border-bottom:none; }
thead th { background:var(--navy); color:#fff; font-weight:600; font-size:.78rem; }
tbody tr:nth-child(even) { background:var(--bg); }
tbody tr:hover { background:var(--accent-soft); }
td.note { color:var(--sub); font-size:.78rem; }
.cat { background:var(--accent-soft); color:var(--navy-2); font-size:.72rem; font-weight:700;
  padding:.15em .5em; border-radius:999px; }
.cat-alt { background:#e7ecf3; color:var(--navy-2); }
.new-badge { display:inline-block; background:var(--accent); color:#fff; font-size:.68rem;
  font-weight:800; padding:.1em .45em; border-radius:5px; letter-spacing:.03em; }

.breadcrumb { font-size:.8rem; color:var(--sub); margin-top:1rem; }
.breadcrumb a { color:var(--sub); }
.lead { color:var(--sub); }
.note { color:var(--sub); font-size:.8rem; }
.contact-cta { margin:1.4rem 0 .6rem; padding:.55rem .8rem; border:1px solid var(--line); border-radius:6px; font-size:.8rem; color:var(--sub); }
.contact-cta a { margin-left:.5em; white-space:nowrap; }
.contact-offer { margin:1.2rem 0; padding:.7rem .9rem; border:1px solid var(--line); border-radius:6px; font-size:.9rem; }
.contact-offer h2 { font-size:1rem; margin:0 0 .4rem; }
.contact-offer p { margin:.3rem 0; }
.more { margin:.9rem 0 0; }
.cta { display:inline-block; background:var(--accent); color:var(--navy); font-weight:700;
  font-size:.85rem; text-decoration:none; padding:.5em 1.1em; border-radius:8px; }
.cta:hover { background:var(--accent-dark); color:#fff; }

.stat-row { display:flex; gap:.8rem; flex-wrap:wrap; }
.stat { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:.7rem 1.1rem; font-size:.75rem; color:var(--sub); min-width:100px;
  text-align:center; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.stat .num { display:block; font-size:1.25rem; font-weight:800; color:var(--navy); }

.digest { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr));
  gap:1rem; }
.digest-card { background:var(--surface); border:1px solid var(--line);
  border-radius:12px; padding:.9rem 1rem 1rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.digest-card h3 { margin:.1em 0 .6em; }
.digest-card h3 a { text-decoration:none; color:var(--navy); }
.digest-card h3 a:hover { color:var(--accent-dark); }
.digest-card .tbl { border:none; box-shadow:none; }
.team-list { list-style:none; margin:0; padding:0; columns:2; font-size:.9rem; }
.team-list li { margin:.25em 0; break-inside:avoid; }

.sponsor .todo { color:var(--sub); background:var(--surface);
  border:1px dashed var(--line); border-radius:12px; padding:.8rem; font-size:.85rem; }

.pr-badge { display:inline-block; background:#166a8422; color:var(--accent-dark);
  font-size:.62rem; font-weight:800; padding:.12em .5em; border-radius:5px;
  letter-spacing:.05em; vertical-align:middle; margin-left:.3em; }
.cta.cta-alt { background:transparent; border:1px solid var(--accent-dark);
  color:var(--accent-dark); }
.cta.cta-alt:hover { background:var(--accent); color:#fff; border-color:var(--accent); }
.cta-band { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:1.1rem 1.3rem 1.3rem; margin-top:2.2rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.cta-band h2 { margin-top:.3em; border:none; padding-left:0; }
.cta-band .pr-badge { margin-left:0; }

.shukatsu-cta-band { display:flex; flex-wrap:wrap; align-items:center; gap:.6rem 1.2rem;
  background:var(--navy); border-radius:12px; padding:1.1rem 1.3rem; margin-top:1.6rem; }
.shukatsu-cta-band-text { margin:0; font-size:.85rem; flex:1 1 220px; color:#fff; }
.shukatsu-banner{max-width:720px;margin:1.6rem auto 0}
.shukatsu-banner a{display:block;border-radius:8px}
.shukatsu-banner a:focus-visible{outline:3px solid #0a7f4f;outline-offset:3px}
.shukatsu-banner img{display:block;width:100%;height:auto;border-radius:8px}
.shukatsu-banner a:hover img{opacity:.92}
@media (max-width:600px){.shukatsu-banner{max-width:none}}
.pr-tag-light { display:inline-block; background:var(--accent); color:var(--navy);
  font-size:.62rem; font-weight:800; padding:.12em .5em; border-radius:5px;
  letter-spacing:.05em; vertical-align:middle; }

.data-cta-band { padding:.8rem 1.1rem; margin:1.4rem 0 0; }
.data-cta-band .cta { max-width:100%; background:#fff; color:var(--navy); }
.related-reads .digest-card h3 { font-size:.9rem; }

.support-cards { display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr));
  gap:1rem; }

.cat-line { font-size:.8rem; margin:.4rem 0; }
.article { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:1.4rem 1.6rem 1.6rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.article h2 { margin-top:1.8em; }
.article h2:first-child { margin-top:.4em; }
.article li { margin:.3em 0; }

.site-footer { background:var(--navy); color:#a9c8db; font-size:.75rem;
  margin-top:3rem; }
.footer-inner { max-width:960px; margin:0 auto; padding:1.4rem 1rem 2rem; }
.footer-brand { color:#fff; font-weight:800; font-size:.95rem; margin:0 0 .3rem; }
.footer-nav { display:flex; gap:1rem; margin:.2rem 0 .8rem; flex-wrap:wrap; }
.footer-nav a { color:#cfe4ee; text-decoration:none; }
.site-footer a { color:#cfe4ee; }

.contact-form { max-width:32rem; margin-top:1.2rem; }
.form-row { margin-bottom:1.1rem; display:flex; flex-direction:column; gap:.35rem; }
.form-row label { font-weight:700; font-size:.85rem; color:var(--navy); }
.form-row .req { display:inline-block; margin-left:.4em; font-size:.68rem; font-weight:700;
  color:#fff; background:var(--accent-dark); border-radius:4px; padding:.05em .4em; vertical-align:middle; }
.form-row input, .form-row select, .form-row textarea {
  font:inherit; padding:.55em .7em; border:1px solid var(--line); border-radius:8px;
  background:var(--surface); color:var(--ink); width:100%; }
.form-row textarea { resize:vertical; }
.form-row input:focus, .form-row select:focus, .form-row textarea:focus {
  outline:2px solid var(--accent); outline-offset:1px; }
.hp-field { position:absolute; left:-9999px; top:-9999px; width:1px; height:1px; overflow:hidden; }
button.cta { border:none; font:inherit; cursor:pointer; }
button.cta:disabled { opacity:.55; cursor:default; }
.form-message { margin-top:1rem; font-weight:700; }
.form-message-ok { color:var(--win, #15803d); }
.form-message-error { color:var(--loss, #b91c1c); }

.sticky-cta { display:none; }
@media (max-width:767px) {
  body.has-sticky-cta { padding-bottom:4.6rem; }
  .sticky-cta { display:flex; align-items:center; gap:.6rem; position:fixed; left:0; right:0;
    bottom:0; z-index:100; background:var(--navy); color:#fff; padding:.6rem .8rem;
    box-shadow:0 -2px 8px rgba(7,26,51,.25); }
  .sticky-cta .pr-badge { background:#ffffff33; color:#fff; margin-left:0; flex-shrink:0; }
  .sticky-cta-text { flex:1; font-size:.75rem; font-weight:700; line-height:1.3; }
  .sticky-cta .cta { flex-shrink:0; font-size:.8rem; padding:.45em .9em; }
  .sticky-cta-close { flex-shrink:0; background:none; border:none; color:#fff; font-size:1.2rem;
    line-height:1; padding:.2em .3em; cursor:pointer; }
}

/* ---- 読者レベル配慮: 図・用語の自動説明・入門バッジ ---- */
.level-badge { display:inline-block; margin:0 0 10px; padding:3px 12px; border-radius:999px;
  background:var(--accent-soft); color:var(--accent-dark); border:1px solid var(--accent);
  font-size:.75rem; font-weight:800; letter-spacing:.04em; }
.article figure.diagram { margin:1.4em auto; text-align:center; }
.article figure.diagram img { max-width:100%; height:auto; display:block; margin:0 auto;
  border:1px solid var(--line); border-radius:6px; background:#fff; }
.article figure.diagram figcaption { margin-top:6px; font-size:.78rem; color:var(--sub); line-height:1.6; }
.term { position:relative; border-bottom:1px dotted var(--accent-dark); color:inherit; cursor:help; text-decoration:none; }
.term:hover, .term.is-open { background:var(--accent-soft); }
.term:focus-visible { outline:2px solid var(--accent-dark); outline-offset:2px; }
.term-tip { display:none; position:absolute; z-index:1000; left:var(--term-shift,0); top:calc(100% + 6px);
  width:min(300px,calc(100vw - 24px)); padding:10px 12px; background:var(--surface); color:var(--ink);
  border:1px solid var(--line); border-radius:8px; box-shadow:0 6px 20px rgba(7,26,51,.18);
  font-size:.82rem; font-weight:400; line-height:1.7; text-align:left; cursor:auto; }
.term-tip img { display:block; max-width:100%; height:auto; margin-top:8px; border:1px solid var(--line); border-radius:4px; }
.term-more { display:block; margin-top:8px; font-size:.75rem; font-weight:700; color:var(--accent-dark); text-decoration:underline; }
.term.is-open > .term-tip { display:block; }
@media (hover:hover) { .term:hover > .term-tip, .term:focus-visible > .term-tip { display:block; } }
@media (max-width:640px) {
  .term { position:static; }
  .term-tip { position:fixed; left:12px; right:12px; top:auto; bottom:62px; width:auto; max-height:50vh;
    overflow:auto; z-index:1000; font-size:.9rem; }
}
.gloss-fig { display:block; max-width:260px; width:100%; height:auto; margin-top:8px;
  border:1px solid var(--line); border-radius:4px; background:#fff; }
tr[id^="term-"] { scroll-margin-top:80px; }
tr[id^="term-"]:target { background:var(--accent-soft); }
"""


def main():
    initial_dates = lastmod.read_sitemap_dates(SITE / "sitemap.xml", SITE_BASE)
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)
    _sitemap_paths.clear()

    data = load_data()
    articles = load_articles()
    if not data["universities"]:
        raise SystemExit("大学データがありません（fetch_all.pyを先に実行）")

    (SITE / "style.css").write_text(STYLE, encoding="utf-8")
    (SITE / "assets").mkdir()
    (SITE / "assets" / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    if ASSETS.exists():
        for f in ASSETS.iterdir():
            if f.is_dir():
                shutil.copytree(f, SITE / "assets" / f.name)
            else:
                shutil.copy(f, SITE / "assets" / f.name)

    from experience import home, calendar, results, my_team
    home(sys.modules[__name__], data, articles)
    build_regions_index(data)
    for code in REGION_ORDER:
        build_region(code, data, articles)
    build_universities(data, articles)
    calendar(sys.modules[__name__], data)
    results(sys.modules[__name__], data)
    results(sys.modules[__name__], data, archive=True)
    my_team(sys.modules[__name__], data)
    for p in data["results"]:
        if p.get("has_detail"):
            build_result_detail(p, data, articles)
    build_articles(articles, data["meta"])
    build_contact(data["meta"])
    build_dashboard(data, articles, data["meta"])
    postprocess.run(SITE, site_base=SITE_BASE)
    write_sitemap_and_robots(articles, initial_dates)
    if articles:
        print(related.report(articles))

    print(f"OK: {len(_sitemap_paths)} pages "
          f"({len(REGION_ORDER)} regions, {len(data['universities'])} universities) in {SITE}")


if __name__ == "__main__":
    main()
