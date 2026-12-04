"""Satış ortaklığı sözleşme şablonu ve temsilci kılavuzunun ticari bölümleri — ERNASA CONTROL'den üretilir.

Belgelerde `<!-- CONTROL:BEGIN ad -->` ve `<!-- CONTROL:END ad -->` arasındaki metin elle düzenlenmez; oranlar,
matrahlar, paketler ve örnekler control.commission_policy + control.billing_catalog'dan, aylık başarı primi
(Ek-2) control.success_bonus'tan yazılır:

    python -m control.sales_documents --write

Yalnızca YENİ sözleşme şablonunu etkiler; imzalanmış sözleşmeler ve kesinleşmiş hak edişler değişmez.
"""
import re
import sys
from pathlib import Path

from . import commission_policy as policy
from .billing_catalog import CATALOG_VERSION, HR_FLOW, PAYMENT_COST_RATE, VAT_RATE, commission_usd, gross_with_vat_usd

ROOT = Path(__file__).resolve().parents[1] / "docs" / "sales"
CONTRACT = ROOT / "satis-ortakligi-sozlesmesi-sablonu.md"
GUIDE = ROOT / "satis-temsilcisi-kullanim-kilavuzu.md"


def _m(value):
    return policy.tr_money(value)


def contract_rates():
    P = policy
    bases = "; ".join(f"{p.name} {_m(p.commission_usd)} USD" for p in HR_FLOW)
    return "\n".join([
        f"4.1. **Matrah.** Komisyon matrahı, ERNASA merkezi fiyat kataloğundaki (sürüm {CATALOG_VERSION}) USD komisyon "
        "matrahıdır. Ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. Yürürlükteki HR FLOW + ATS "
        f"matrahları: {bases}.",
        "",
        "4.2. **Oranlar.** Oranlar ve örnekler Ek-1'dedir. ERNASA CONTROL politikası:",
        *[f"- {rule}" for rule in P.POLICY_RULES],
        "- kısmi dönem, indirimli veya aynı ay içinde birden fazla yükseltme gibi tahsilatla uyumu belirsiz durumlarda",
        "  hak ediş ERNASA incelemesi sonucunda belirlenir.",
    ])


def contract_annex():
    P = policy
    cost, vat = P.pct_text(PAYMENT_COST_RATE), P.pct_text(VAT_RATE)
    lines = [f"Satış fiyatlarına %{cost} ödeme maliyeti dahildir; KDV %{vat} ayrıca uygulanır. Komisyon matrahına ödeme "
             "maliyeti ve KDV dahil değildir.", "",
             f"| Paket | Pozisyon | Aylık CV | İK kullanıcısı | KDV hariç satış (USD) | KDV dahil (USD) | Komisyon matrahı (USD) "
             f"| İlk dönem %{P.ACQUISITION_FIRST} | Sonraki dönem %{P.ACQUISITION_LATER} |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for p in HR_FLOW:
        lines.append(f"| {p.name} | {p.positions} | {p.capacity} | {p.hr_users} | {_m(p.monthly_usd)} | "
                     f"{_m(gross_with_vat_usd(p.monthly_usd))} | {_m(p.commission_usd)} | "
                     f"{_m(commission_usd(p.commission_usd, P.ACQUISITION_FIRST))} | "
                     f"{_m(commission_usd(p.commission_usd, P.ACQUISITION_LATER))} |")
    lines += ["", f"**Paket yükseltme (yükseltme ayı: {P.upgrade_month_text()}; sonraki dönemler yeni paket × %{P.UPGRADE_LATER}):**", "",
              f"| Yükseltme | Yükseltme ayı · matrah farkı × %{P.UPGRADE_MONTH} (USD) | Sonraki dönem (USD) |", "|---|---:|---:|"]
    lines += [f"| {a} → {b} | {_m(m)} | {_m(l)} |" for a, b, m, l in P.upgrade_examples()]
    lines += ["", f"**Örnekler (satışta uygulanan kur {_m(P.EXAMPLE_FX)} TL):**", "",
              "| Durum | USD hesap | Kesinleşen TL |", "|---|---|---:|"]
    lines += [f"| {label} | {calc.replace('$', '')} | {tl.replace(' TL', '')} |"
              for label, calc, _fx, tl in P.calculation_examples()]
    return "\n".join(lines)


def guide_rules():
    return "\n".join([f"- {rule}" for rule in policy.POLICY_RULES] + [
        "- Komisyon USD olarak iki haneye yuvarlanır, TL hak ediş müşterinin satış işleminde uygulanan TCMB USD döviz satış",
        "  kuruyla tahsilat doğrulandığında kesinleşir. Sonraki kur değişiklikleri tutarı değiştirmez.",
        "- Ödeme: tahsilatı izleyen ayın 1–15'i arasında, TL olarak, CONTROL onayıyla.",
        "- Belirsiz durumlar (indirimli/kısmi dönem, aynı ay içinde birden fazla yükseltme) CONTROL incelemesine alınır.",
        "- Sona ermiş aboneliği farklı bir ayda yeniden kazandığınızda yeni fırsat ve teklif açın; eski fırsatın ödeme bağlantısıyla",
        "  yapılan yeniden kazanım otomatik hak ediş oluşturmaz, CONTROL incelemesine gider.",
    ])


def success_bonus():
    """Ek-2 / kılavuz: aylık başarı primi (kilitli tarife ve kurallar CONTROL success_bonus modülünden)."""
    from . import success_bonus as sb
    rows = [f"| {a} – {b} | {x} |" if b != "ve üzeri" else f"| {a} ve üzeri | {x} |" for a, b, x in sb.tariff_rows()]
    return "\n".join(["| Aylık uygun satış matrahı | Başarı primi |", "|---|---:|", *rows, "",
                      *[f"- {rule}" for rule in sb.RULES],
                      "- Örnek: Ocak 2027'de 650 USD uygun satış yapan temsilci 162,50 USD normal komisyon ve 25 USD başarı primi kazanır.",
                      "  Prim Şubat başında CONTROL onayıyla kesinleşir; onay günündeki TCMB USD döviz satış kuru (ör. 42,00) ile 1.050,00 TL",
                      "  olarak sabitlenir ve 1–15 Şubat arasında ödenir.",
                      "- Sales Hub'da ay içindeki prim **tahminidir**; yalnız CONTROL onayıyla kesinleşen prim kesinleşmiş kazanç olarak gösterilir.",
                      "- İade veya kısmi iade sonrası prim yeniden incelenir; fazla ödeme silinmez, sonraki aylara mahsup edilir."])


SECTIONS = {CONTRACT: {"oranlar": contract_rates, "ek-1": contract_annex, "ek-2": success_bonus},
            GUIDE: {"kurallar": guide_rules, "basari-primi": success_bonus}}


def render(path):
    text = path.read_text(encoding="utf-8")
    for name, build in SECTIONS[path].items():
        pattern = re.compile(rf"(<!-- CONTROL:BEGIN {re.escape(name)} -->\n).*?(\n<!-- CONTROL:END {re.escape(name)} -->)", re.S)
        if not pattern.search(text):
            raise ValueError(f"{path.name}: CONTROL bölümü bulunamadı: {name}")
        text = pattern.sub(lambda m: m.group(1) + build() + m.group(2), text)
    return text


def write():
    for path in SECTIONS:
        path.write_text(render(path), encoding="utf-8")


if __name__ == "__main__" and "--write" in sys.argv:
    write()
