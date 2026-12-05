# Pricing — do series ka price kya rakhein

Abhi dono ₹299 hain. Ye galat hai — do alag cheezon ka ek price student ko confuse karta hai aur tumhara premium product sasta dikhata hai.

## Recommendation

| Series | Tests | Price | Per test | Kya hai |
|---|---|---|---|---|
| **Chapter-wise practice** | 24 | **₹149** | ₹6.2 | entry tier — jaldi decision, kam risk |
| **Full-length test series** | 16 | **₹299** | ₹18.7 | main product (price same rakho) |
| Dono saath | — | ₹399 (baad me) | — | average order value badhega |

## Kyun full test mehnga, chapter-wise sasta

Per-test number dekho to chapter-wise sasta lagta hai (₹6 vs ₹18). Par **exam time** dekho:

| Series | Test ka time | Total exam time | Price | **Per hour** |
|---|---|---|---|---|
| Chapter-wise | ~30–45 min | ~12–18 ghante | ₹149 | ₹8–12 |
| Full-length | 180 min | 48 ghante | ₹299 | **₹6.2** |

Full series me **3–4 guna zyada exam practice** hai. Isliye full-length premium hai — aur students bhi ise premium samajhte hain (Allen/Aakash me full tests hi mehnge hote hain, chapter tests sasta add-on).

## Kyun dono ₹299 nahi rakhna chahiye

1. **Confusion:** same price = "same cheez hai kya?" Student decide nahi kar pata, chhod deta hai.
2. **₹299 ka anchor toot jata hai:** jab 24 tests bhi ₹299 aur 16 tests bhi ₹299, to full series ki value dikhti hi nahi.
3. **Entry point nahi banta:** jin students ke paas ₹300 nahi, wo dono chhod dete hain. ₹149 unhe andar laata hai.

## Founder studio me kya karna hai

1. Chapter-wise series kholo → **price ₹149** set karo (`price_paise = 14900`)
2. Full test series → **₹299 hi rehne do** (`29900`)
3. Dono ke **title/description** aise likho ki farak saaf ho:

| Series | Title suggestion | Description (pehli line) |
|---|---|---|
| Chapter-wise | `NEET 2027 — Chapter-wise Practice` | `24 short chapter tests. Ek chapter khatam, usi din ka test.` |
| Full test | `NEET 2027 — Full-Length Test Series` | `16 full papers, 180 minutes each, real exam interface.` |

4. Card par automatic dikhega: **₹6 per test · 24 tests planned** aur **₹18 per test · 16 tests planned**

## Aage kab price badhana

Full series ₹299 → **₹349** tab karo jab:
- kam se kam **10 paid students** ho jayein
- 3–4 log **khud review** de dein (screenshot ya message)
- 16 me se kam se kam **8 tests live** hon

Usse pehle badhaya to "mehnga hai" wali baat sach ho jayegi — bina proof ke.

## Kya nahi karna

- Dono ko ₹199 karke "sasta" mat dikhao — revenue aadha, volume double nahi hoga
- ₹99 me dono dene ki soche bhi mat — ₹299 wale buyer ko dhokha lagega aur wapas ₹299 karne par bharosa tootega
- Ek hi series ka price baar-baar badalna — students screenshot lekar compare karte hain

---

# Price badalne par purane students ka kya hota hai

**Chhota jawab: kuch nahi. Koi extra paisa nahi, koi dobara payment nahi.** Jo ₹149 me kharid chuka, wo us series ka lifetime access rakhta hai.

## Code me kya hota hai (verify kiya)

1. **Purchase ke waqt price fix ho jata hai.** Checkout row (`payments_packcheckout`) me `amount_paise` us din ka price save hota hai. Baad me series ka price badalne se us row par koi asar nahi.
2. **Access ek grant hai jo khatam nahi hota.** Series kharidne par `units=1, remaining=1` ka grant banta hai. `debit()` sirf pdf / classroom / activation credits par chalta hai — series grant tests dene se ghatta nahi. Isliye access lifetime hai.
3. **Checkout page par khud likha hai:** "Access to this series and its future published tests".

## Do edge cases jo system already sambhalta hai

| Situation | Kya hota hai |
|---|---|
| Student ne ₹149 par checkout khola, tumne beech me price ₹299 kar diya | Purana checkout **₹149 par hi** rehta hai; naya student ₹299 deta hai |
| Student purana page refresh karke ₹149 bhejne ki koshish kare jab price ₹299 ho gaya | Server mana kar deta hai: "The price changed. Review the current price before continuing." |

## Lekin ek asli risk hai

Jo bhi **naya test** tum us series me aage add karoge, wo ₹149 wale students ko **free** milega (kyunki access series-level hai, test-level nahi).

**Isliye:**
- Iss series me kitne tests honge, wo **abhi fix karo** (16 full / 24 chapter-wise)
- Agla batch ya agla saal (NEET 2028) = **nayi series banao**, purani me tests append mat karo
- Purane buyers se "difference" kabhi mat maango — system me aisa hai hi nahi, aur maangne se bharosa toot jayega

## Launch price likhne ka tarika

- `Launch price ₹149 — pehle 20 students tak` (phir ₹299)
- ya `₹149 sirf 31 December tak`

Dono me purane buyers lifetime ₹149 par rahenge. Ye theek hai — wo tumhare shuruaati students hain, unhe reward milna chahiye.
