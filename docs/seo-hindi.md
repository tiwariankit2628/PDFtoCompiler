# SEO — jo add hua, aur aage kya karna hai

## 1. Code me kya add hua (`apps/core/seo.py`)

| Cheez | URL | Kaam |
|---|---|---|
| **robots.txt** | `/robots.txt` | Google ko batao kya dekh sakta hai, kya nahi |
| **sitemap.xml** | `/sitemap.xml` | Har public page ki list — sirf wo page jo **abhi khulte hain** |
| **JSON-LD** | series page ke `<head>` me | Google ko batao "ye Course hai, price ₹149, free test hai" |

### robots.txt me kya band hai

```
Disallow: /founder/     (tumhara studio)
Disallow: /auth/        (login, register)
Disallow: /payments/    (checkout)
Disallow: /questions/
Disallow: /exams/       (test dene wale page — login chahiye)
Disallow: /library/
Disallow: /healthz/
```

Django admin ka path **jaan-boojh kar nahi likha** — wo secret hai, robots.txt public file hai.

### Sitemap me kaunse page hain

- Home, test-series catalogue, about, contact, terms, privacy, refund policy
- **Har wo series jiska kam se kam ek test khulta hai** — khaali series sitemap me nahi aayegi (warna Google ko 404 milta, aur site ki trust girti hai)

### Structured data (JSON-LD) ka fayda

Google ko pehle se pata chal jata hai: naam, description, price, currency, free test hai ya nahi. Isse search result me **price wala rich result** dikhne ka chance banta hai. Data wahi rows se aata hai jo page par dikhte hain — kabhi farak nahi padega.

---

## 2. Deploy ke baad check karo

```bash
curl -s https://parikshara.in/robots.txt
```
```bash
curl -s https://parikshara.in/sitemap.xml | head -40
```

- robots me `Sitemap: https://parikshara.in/sitemap.xml` dikhna chahiye
- sitemap me **https** URLs hone chahiye (`http://` nahi) — galat ho to `.env` me `PUBLIC_BASE_URL=https://parikshara.in` set hai ya nahi dekho

Rich result test: <https://search.google.com/test/rich-results> → series page ka URL dalo → "Course" detect hona chahiye.

---

## 3. Google Search Console me submit karo (ek baar ka kaam)

1. <https://search.google.com/search-console> → **Add property**
2. **Domain** choose karo (best) → `parikshara.in`
3. Google ek **DNS TXT record** dega → apne domain provider (jahan se parikshara.in liya) ke DNS me add karo
   - ya **URL prefix** choose karo → `https://parikshara.in` → verify by DNS/HTML
4. Verify hone ke baad: **Sitemaps** → `sitemap.xml` → Submit
5. **URL Inspection** me apna test-series page dalo → **Request indexing**

**Important:** indexing me **3 din se 3 hafte** lag sakte hain. Roz request mat karo — ek baar kaafi hai.

---

## 4. Content plan — 20 page (yahi asli SEO hai)

Sitemap darwaze kholta hai, **content** logon ko andar laata hai. Har page ek asli sawaal ka jawab ho, bhara hua na ho.

| # | Page ka topic | Target keyword | Angle (page par kya hoga) |
|---|---|---|---|
| 1 | JEE Main mock test free | "jee main mock test free" | free test kaise de, kitne sawaal, kitna time |
| 2 | NEET mock test free | "neet mock test free" | wahi NEET ke liye |
| 3 | Chapter wise test series JEE | "chapter wise test series jee" | 24 chapter tests ka structure |
| 4 | Chapter wise test series NEET | "chapter wise test series neet" | wahi NEET |
| 5 | PDF se test kaise banaye | "pdf se test kaise banaye" | 5 step, screenshot ke saath |
| 6 | Test series kharidne se pehle 5 sawal | "best test series for jee" | buying guide, honest comparison |
| 7 | JEE Main ka pattern 2027 | "jee main exam pattern 2027" | official pattern, marks, sections |
| 8 | NEET ka pattern 2027 | "neet exam pattern 2027" | wahi |
| 9 | Ghar se mock test kaise de | "mock test at home jee" | interface ka tour |
| 10 | Test ke baad analysis kaise kare | "mock test analysis" | score ko kaise padhe |
| 11 | Negative marking ka hisaab | "jee negative marking" | example ke saath |
| 12 | Speed kaise badhaye | "jee mains speed tips" | 5 tips, timer practice |
| 13 | Time management 3 ghante | "jee main time management" | section-wise plan |
| 14 | Teachers ke liye test banane ka tarika | "online test for coaching class" | classroom code kaise kaam karta hai |
| 15 | Classroom code se test kaise le | "classroom test code" | student ke liye guide |
| 16 | 30 din ka study + test plan | "jee 30 day study plan" | din-wise table |
| 17 | Test series vs coaching test | "test series vs coaching test" | honest comparison |
| 18 | Free test dene ka fayda | "free mock test jee" | kya seekhne ko milta hai |
| 19 | Answer key kaise check hoti hai | "jee answer key" | reviewed key ka process |
| 20 | Parikshara vs market price | "cheap test series jee" | per-test price table (sach) |

**Rule:** har page 600–900 shabd, ek asli screenshot, aur neeche ek CTA ("pehla test free"). 20 thin pages se **1 accha page** behtar hai — Google thin content ko punish karta hai.

---

## 5. Teen cheezein jo SEO ko sabse zyada hilati hain

1. **Speed** — page 3 second me khule. Tumhari site already halki hai, par screenshots/images compress karna
2. **Mobile** — 90% student phone se aayega. Har page phone par test karo
3. **Asli link** — Telegram groups, Quora answers, YouTube description, college WhatsApp groups. 5 asli link > 500 fake link

---

## 6. Kya mat karna (penalty ka risk)

- ❌ Kisi aur ka content copy-paste (Google duplicate detect karta hai)
- ❌ "Backlink de do, paisa le lo" wale link farms
- ❌ Chhupi hui text ya keyword thoosna (hidden text / keyword stuffing)
- ❌ 100 thin pages ek saath daalna
- ❌ Sitemap me wo page dalna jo abhi khulta nahi

---

## 7. Timeline — sach me kya expect karein

| Kab | Kya hoga |
|---|---|
| Din 1–3 | Google sitemap padhega (Search Console me "Discovered" dikhega) |
| Hafte 1–3 | Brand name search ("parikshara") par site aayegi |
| Mahina 1–3 | Long-tail keyword ("pdf se test kaise banaye") par aane lagegi |
| Mahina 3–6 | "jee mock test free" jaise words par chance banega |
| Mahina 6+ | Content badhane par compound hoga |

**Yani:** SEO aaj traffic nahi dega. Instagram aaj dega. Dono chalao — SEO ko 6 mahine ka khel samjho, mahine me 2 page likho aur bas.


---

## 3. Doosra pass — jo add hua (2026-11)

| Cheez | Kahan | Kya karta hai |
|---|---|---|
| Description + canonical + OG (image, width/height, locale) | har public page (`templates/base.html`) | Google ko saaf summary, ek hi address, aur Telegram/WhatsApp pe **thumbnail wala preview** |
| `og-default.png` | `static/brand/og-default.png` (1200×630) | Link share karne pe dikhne wali card. `python tools/build_og_image.py` se dobara ban sakti hai |
| Organization + WebSite JSON-LD | har public page | Google ko brand + search box ka pata chalta hai (sitelinks ka base) |
| BreadcrumbList / ItemList | series page / catalogue | Search result me trail aur list rich result |
| `updated_at` on TestSeries | migration `0023` | sitemap me asli `lastmod` — freshness signal |
| Canonical host 301 | `apps/core/seo.py: CanonicalHostMiddleware` | `www.parikshara.in` → `parikshara.in`, ek hi version index hota hai. `/healthz/` aur IP se aane wali probe ko chhodta hai |
| noindex | dashboard, founder, payments, auth, exams | Private pages galti se index na hon |
| Search Console + Bing verification | `.env`: `GOOGLE_SITE_VERIFICATION`, `BING_SITE_VERIFICATION` | Tag sirf tab render hota hai jab value set ho |
| GA4 | `.env`: `GA4_MEASUREMENT_ID` | Sirf indexable public pages pe load hota hai, IP anonymised |
| WOFF2 fonts | `static/fonts/*.woff2` + preload | Manrope 160→52 KB, Grotesk 133→48 KB, Devanagari 626→257 KB |

### Naye env variables (production `.env`)

```text
PUBLIC_BASE_URL=https://parikshara.in
CANONICAL_HOST=parikshara.in
GOOGLE_SITE_VERIFICATION=...   # Search Console → HTML tag ki value
BING_SITE_VERIFICATION=...     # Bing Webmaster Tools
GA4_MEASUREMENT_ID=G-XXXXXXXXXX
```

### Deploy ke baad ek baar

1. `curl -s https://parikshara.in/robots.txt` — Sitemap line `https://parikshara.in/...` honi chahiye.
2. Search Console → **Sitemaps** → `https://parikshara.in/sitemap.xml` submit.
3. Search Console → **URL Inspection** → home page → *Request indexing*.
4. Telegram pe link paste karke dekho — thumbnail aana chahiye (cache 1-2 min).
5. Rich Results Test: `https://search.google.com/test/rich-results?url=https://parikshara.in/test-series/`

---

## 4. Content pages (answer-first)

Catalogue page "neet mock test" pe rank nahi karega, kyunki usme sawaal ka jawab
likha hi nahi hota. Isliye teen landing pages bane — ek-ek search ke liye:

| URL | Kaunsi search | Kya hai |
|---|---|---|
| `/neet-mock-test/` | neet mock test / free neet mock test | 180 questions, 180 min, +4/−1, paper kaise banta hai, key review, attempt karne ka tarika |
| `/jee-main-mock-test/` | jee main mock test | 75-question pattern (90 wala purana), 5 numerical per subject, integer answer ki handling |
| `/neet-syllabus/` | neet syllabus | 14 papers ka plan — 9 part tests + 5 full tests, 30% revision rule, syllabus PDF download (`static/guides/`) |

Sabhi pages pe: ek `<h1>`, FAQ block (accordion) + wahi list `FAQPage` schema me
(ek hi Python list se aati hai, isliye dono kabhi alag nahi ho sakte),
`BreadcrumbList`, canonical, aur footer se site-wide link.

Copy ke rules — inhe todna mat:

- Sirf wahi claim jo product karta hai: full-length paper, server-side timer,
  reviewed key, ek attempt per paper, pehla test free, score + section split +
  question-wise review + comparison.
- **Koi banaya hua number nahi** — "50,000 students", "AIR prediction",
  "100% guaranteed" jaise shabd nahi.
- Price content page pe nahi likhi; wo series page se aati hai (ek hi jagah sach).

Live series cards sirf tab dikhte hain jab us series me kam se kam ek paper ready
ho (`live_series_cards()`), warna "being prepared" wala box aata hai.

### Agla content (jab likhna ho)

`/jee-main-syllabus/`, `/previous-year-papers/` (asli PYQ bibliography na ho to mat
likho), aur `/chapter-wise-practice/`. Har page pe wahi pattern: sawaal ka seedha
jawab pehle paragraph me, phir detail, phir FAQ.

---

## 5. Ek baar ka setup (GSC / Bing / GA4) + ranking plan

Poora step-by-step `docs/seo-setup.md` me hai: Search Console (DNS ya HTML tag),
Bing Webmaster (ChatGPT/DuckDuckGo isi index se chalte hain), GA4 + consent banner
(DPDP ke liye), aur "neet test series" pe rank karne ka 3–6 mahine ka plan.

Deploy ke baad ek command sab check kar deta hai:

```bash
sudo -u parikshara .venv/bin/python manage.py seo_check
```
