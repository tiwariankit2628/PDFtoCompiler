# SEO setup — Search Console, Bing, GA4, aur "NEET test series" pe dikhna

Ye doc do hisson me hai: **A) ek baar ka setup** (30–40 min) aur **B) ranking plan**
(jo 3–6 mahine chalta hai). Code me sab kuch pehle se hai; yahan sirf values bharne
aur submit karne ki baat hai.

Sach pehle: koi bhi code change "NEET test series" search pe **kal se** rank nahi
dilata. Google ko (1) page chahiye jo us sawaal ka jawab de, (2) bharosa chahiye ki
site asli hai, aur (3) waqt chahiye — naya page usually 2–8 hafte me rank karna
shuru karta hai. Jo cheezein turant ho sakti hain wo neeche hain.

---

## A) Ek baar ka setup

### A1. Environment variables

`.env` me (production):

```text
PUBLIC_BASE_URL=https://parikshara.in
CANONICAL_HOST=parikshara.in

GOOGLE_SITE_VERIFICATION=
BING_SITE_VERIFICATION=
GA4_MEASUREMENT_ID=
GA4_CONSENT_REQUIRED=True
```

`GOOGLE_SITE_VERIFICATION` / `BING_SITE_VERIFICATION` khaali ho to unka meta tag
render hi nahi hota — koi error nahi. `GA4_MEASUREMENT_ID` khaali ho to analytics
script load hi nahi hota.

### A2. Google Search Console

**Domain property (recommended, DNS se verify):**

1. <https://search.google.com/search-console> → *Add property* → **Domain** →
   `parikshara.in`.
2. Ye ek TXT record dega, jaise `google-site-verification=abc123...`.
3. Domain ke DNS panel (GoDaddy / Cloudflare / Hostinger) me **TXT record** add karo:
   name `@`, value wo poora string. TTL default.
4. 10–30 min baad *Verify*. DNS wale method me `.env` chhedne ki zaroorat nahi,
   isliye `GOOGLE_SITE_VERIFICATION` khaali hi rehne do.

**HTML tag method (agar DNS nahi chhedna):**

1. *Add property* → **URL prefix** → `https://parikshara.in`.
2. *HTML tag* → value copy karo → `.env` me `GOOGLE_SITE_VERIFICATION=...` →
   `sudo systemctl restart parikshara` → *Verify*.

**Verify hone ke baad (ye zaroor karo):**

1. *Sitemaps* → `sitemap.xml` → Submit. Status "Success" hona chahiye.
2. *URL Inspection* → `https://parikshara.in/` → **Request indexing**.
3. Wahi teen naye pages ke liye: `/neet-test-series/`, `/neet-mock-test/`,
   `/neet-syllabus/`.
4. *Settings → Crawl stats* 3–4 din baad dekho: 404 nahi hone chahiye.

### A3. Bing Webmaster Tools (Bing + DuckDuckGo + ChatGPT search)

1. <https://www.bing.com/webmasters> → *Add site* → `https://parikshara.in`.
2. Sabse tez tarika: **"Import from Google Search Console"** — verification aur
   sitemap dono automatically aa jate hain.
3. Manual: *Verify* → **Meta tag** → `content` ki value `.env` me
   `BING_SITE_VERIFICATION=...` → restart → Verify.
4. *Sitemaps* → `https://parikshara.in/sitemap.xml` submit.

> Bing ka index DuckDuckGo aur ChatGPT ke search me use hota hai — isliye ye
> "chhota Google" nahi hai, ye AI search ka darwaza hai.

### A4. Google Analytics 4 (visitor counting)

1. <https://analytics.google.com> → *Admin* → **Create property** →
   `Parikshara`, timezone India, currency INR.
2. *Data stream* → **Web** → `https://parikshara.in` → Measurement ID milega
   (`G-XXXXXXXXXX`).
3. `.env` me `GA4_MEASUREMENT_ID=G-XXXXXXXXXX` → restart.

**Consent kaise chalta hai (DPDP-safe):**

- Page khulte hi **koi** analytics script load nahi hota.
- Neeche ek patli bar aati hai: *Allow analytics* / *No thanks*.
- "Allow" pe hi `gtag.js` inject hota hai (`static/js/analytics-consent.js`).
- "No thanks" bhi yaad rehta hai; privacy page pe *reset my analytics choice* se
  badla ja sakta hai.
- Dashboard, exam window, payments — in pages pe GA4 **kabhi** load nahi hota,
  chahe user allow kar chuka ho. (`SEO_INDEXABLE` gate.)

Agar aapke paas pehle se koi aur consent tool hai, to `GA4_CONSENT_REQUIRED=False`
karke banner hata sakte ho — warna use True hi rakho, kanooni requirement hai.

### A5. Deploy ke baad 2 minute ka check

```bash
cd /var/www/parikshara/shared/repo
sudo -u parikshara .venv/bin/python manage.py seo_check
```

Ye batata hai: kaunsi env value set hai, har public page ka status + description +
canonical + schema, robots me Sitemap line, aur sitemap me kitne URL hain. Kuch
gadbad ho to exit code 1 ke saath naam leke batata hai.

Bahut jaldi chahiye:

```bash
curl -s https://parikshara.in/robots.txt
curl -s https://parikshara.in/ | grep -i "og:image\|google-site-verification"
```

---

## B) "NEET test series" pe dikhne ka plan

Sach: `neet test series` ek **bhaari** keyword hai — Allen, Aakash, PW, Vedantu
uspe saal se rank kar rahe hain, aur unke hazaaron backlink hain. Mahina bhar me
#1 aana realistic nahi hai. Jo realistic hai:

| Keyword bucket | Example | Kitna waqt | Kaunse page |
|---|---|---|---|
| **Long tail** (jeetne layak, pehle) | "neet test series with free test", "neet mock test 180 questions pdf", "neet test series syllabus pdf", "neet 2027 test series price" | 3–8 hafte | `/neet-test-series/`, `/neet-mock-test/`, `/neet-syllabus/` |
| **Product/pattern** | "neet mock test nta pattern", "neet answer key review", "neet full length mock test online free" | 4–12 hafte | `/neet-mock-test/` |
| **Head term** | "neet test series" | 6–12 mahine | `/neet-test-series/` + backlinks |

### Jo abhi ho chuka hai (on-page)

- `/neet-test-series/` — exact phrase h1, title aur description me; FAQ + `FAQPage`;
  live series ka `ItemList`; 900+ words original copy.
- `/neet-mock-test/`, `/neet-syllabus/`, `/jee-main-mock-test/` — same pattern.
- Test series catalogue ka h1 ab "NEET & JEE Main test series".
- Home hero ka paragraph "NEET (UG) and JEE Main test series" bolta hai.
- Footer se har page pe teeno content pages ka link (internal linking).
- Har series page ka title `… test series` + test count; `Course` schema.
- Sitemap me `<lastmod>` — series me paper add karne pe freshness signal.

### Jo aage karna hai (impact ke order me)

1. **Har live series ka page bhardo** — khaali series page par Google kuch rank
   nahi karta. Har series me kam se kam 3 published papers, syllabus PDF, aur
   "is series me kya hai" paragraph.
2. **Content cadence: hafte me 1 page.** Agle pages: `/jee-main-test-series/`,
   `/neet-previous-year-papers/` (asli PYQ ho to hi), `/chapter-wise-practice/`,
   `/neet-test-series-vs-coaching/`. Har page: sawaal ka seedha jawab pehle
   paragraph me.
3. **Internal links badhao** — har content page se 2 series pages aur 2 doosre
   content pages; series page se syllabus page.
4. **Backlinks (yahi asli difference hai):**
   - YouTube: har video ke description me `https://parikshara.in/neet-test-series/`.
   - Quora / Reddit r/JEENEETards / Telegram: sawaal ka asli jawab likho, phir
     "poora breakdown yahan hai" + link. Spam nahi — ek helpful jawab.
   - Aas-paas ke coaching/school ke "resources" page pe free mock test ka link
     (unke students ke liye free paper — dono ko fayda).
   - Apna free syllabus PDF kisi bhi NEET Telegram group me share karo — PDF ke
     andar `parikshara.in/neet-syllabus/` ka link ho.
5. **Reviews/testimonials** asli students se — Google "brand + reviews" signal
   deta hai aur click-through badhta hai.
6. **Hafte me ek baar GSC → Performance** dekho: kaunse queries se impressions
   aa rahe hain, jahan position 8–20 hai wahan title/description sudhaaro. Ye sabse
   sasta win hai.

### Kya na karo

- Exact keyword ko har jagah thoosna (keyword stuffing) — 2026 me ye nuksan karta hai.
- Kisi aur ka PYQ paper "apna" bolke publish karna — duplicate content + copyright.
- Kharide hue backlinks / link farms.
- Ek hi content ko 3 URL pe daalna (duplicate). Isliye `/neet-test-series/` aur
  `/neet-mock-test/` ka angle alag rakha gaya hai: ek **kharidne** wala sawaal, ek
  **paper** wala.

### Success kaise naapo

| Signal | Kahan | Kab |
|---|---|---|
| Pages indexed | GSC → Pages | 1–2 hafte |
| Impressions 0 se upar | GSC → Performance | 2–4 hafte |
| Long-tail queries jinpe position < 20 | GSC → Queries | 4–8 hafte |
| Signups jo Google se aaye | GA4 → Acquisition | 4 hafte+ |
| "neet test series" pe top 20 | GSC → Queries | 3–6 mahine (backlinks ke saath) |
