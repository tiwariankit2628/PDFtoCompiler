# Where every piece of data lives

One page to answer "ye data kahan store ho raha hai?" for Parikshara.

Everything the site shows is either **a row in PostgreSQL** or **a file on the
server disk**. Nothing is stored in the browser, and nothing is stored only in
memory.

---

## 1. The three storage places

| Place | What lives there | Path / name |
|---|---|---|
| **PostgreSQL database** | users, series, slots, tests, questions, attempts, answers, payments, credits, audit logs | DB name in `DB_NAME` of `/var/www/parikshara/shared/.env` |
| **Private file storage** | uploaded PDFs, extracted question crops, figures, page images — served only through authorised Django views | `PRIVATE_PRACTICE_ROOT` → `/var/www/parikshara/shared/private_practice/` |
| **Public media** | nothing sensitive; legacy public uploads | `/var/www/parikshara/shared/media/` |
| Static assets (CSS/JS/brand) | collected at deploy | `/var/www/parikshara/current/staticfiles/` |
| Secrets and switches | keys, passwords, mode flags | `/var/www/parikshara/shared/.env` (chmod 600) |
| Logs | every request error and traceback | `journalctl -u parikshara` |

Backups therefore need **two** things: a `pg_dump` of the database **and** the
`shared/private_practice/` folder. A database backup alone loses every PDF,
crop and figure.

---

## 2. The series catalogue card, field by field

The card on `/exams/series/` (`templates/exams/series_catalog.html`) is built
from `exams_testseries` plus two counts:

| On the card | Source | Stored? |
|---|---|---|
| `01`, `02`, `03` badge | `forloop.counter` in the template | ❌ computed per page, not stored |
| `₹299.00` | `exams_testseries.price_paise` (`29900` paise) | ✅ |
| `UNLOCKED` / `FREE` | `has_series_access(user, series)` → `payments_creditgrant` + `payments_seriesaccess`; `FREE` when `price_paise = 0` | ❌ computed from the payment ledger |
| Title (`NEET 2027 Chemistry Chapterwise Mastery`) | `exams_testseries.title` | ✅ |
| Grey line (`Complete Physical, Organic, Inorganic & Practical Chemistry`) | `exams_testseries.subject` | ✅ |
| `24 tests` | `exams_testseries.expected_tests` | ✅ |
| `24 added` | count of `exams_seriesslot` rows for the series whose `exam_id` is not null | ❌ computed |
| `1 free` | `exams_testseries.free_test_count` | ✅ |
| Pink paragraph | `exams_testseries.description`, cut to 22 words | ✅ |
| `View series` link | `exams_testseries.id` | ✅ |

Which series a student sees at all is decided by `exams_testseries.track`
(`jee` / `neet`) matching `accounts_user.exam_track`, and only series with
`is_active = true` appear.

### Inside one series

| On the series page | Source |
|---|---|
| Card number `01..24` | `exams_seriesslot.position` |
| Card title | `exams_exam.title` via `exams_seriesslot.exam_id` |
| `60 min · 45 questions` | `exams_exam.duration_minutes`, `exams_exam.total_questions_count` |
| `Not published yet` | `exams_seriesslot.exam_id` is null |
| `Closed by the academy` | `exams_exam.status` / open flag |
| `Start test` / `Resume` / `View result` | `exams_examattempt` for this student |

---

## 3. Every table, grouped by feature

Default Django table names (`<app>_<model>`), no custom `db_table` is used.

### Accounts — `apps/accounts`
| Table | Holds |
|---|---|
| `accounts_user` | every account: name, email, username, role, exam track, password hash, verification state |
| `accounts_googleidentity` | Google sign-in link (subject → user) |
| `accounts_googleoauthstate` | short-lived OAuth state for an in-flight Google login |

### Core / security — `apps/core`
| Table | Holds |
|---|---|
| `core_auditlog` | append-only record of every privileged action (publish, refund, grant) |
| `core_founderaccess` | who is a founder, encrypted TOTP secret, access version |
| `core_loginevent` | login attempts and their outcome |
| `core_activitytrackingstate` | activity-tracking bookkeeping |

### Exams — `apps/exams`
| Table | Holds |
|---|---|
| `exams_category` | exam categories/subjects |
| `exams_exam` | a test: title, duration, marks, status, shuffle rules, creator |
| `exams_examquestion` | question ↔ exam link, order, section, marks, negative marks |
| `exams_examattempt` | one student's run at a test: timer, status, score |
| `exams_examresponse` | the answers saved for one question in one attempt |
| `exams_examsecuritylog` | page-switch / focus warnings |
| `exams_classroomsession`, `exams_classroomparticipant` | live classroom tests and who joined |
| `exams_testseries` | **series card** (title, subject, description, price, tests, free count, track, active) |
| `exams_seriesslot` | **one numbered card inside a series**; empty, holds a source PDF, or holds a published test |
| `exams_classroomactivation` | 24-hour teacher activations |

### Questions and PDFs — `apps/questions`
| Table | Holds |
|---|---|
| `questions_questionpaperupload` | an uploaded PDF: title, category, extraction mode, private file path, uploader |
| `questions_extractedquestion` | raw extraction result per question (text, options, crop coordinates) |
| `questions_extractedfigure` | figures found during extraction |
| `questions_question` | the reviewed question (statement, type, answer status, private image) |
| `questions_questionoption` | A/B/C/D options, which is correct |
| `questions_questionfigure` | images attached to a reviewed question |
| `questions_aianswersuggestion` | AI-proposed answer keys awaiting human confirmation |
| `questions_practicelocalestimate` | local extraction cost/time estimate |
| `questions_solutionupload` | uploaded solution PDFs |

PDF bytes themselves are **not** in the database — only the path is. The file
sits in `PRIVATE_PRACTICE_ROOT`.

### Library — `apps/library`
`library_librarychapter`, `library_librarypage`, `library_librarypagequestion`,
`library_libraryanswer` — the page-wise NCERT library and its page questions.

### Payments — `apps/payments`
| Table | Holds |
|---|---|
| `payments_packcheckout` | one purchase attempt: product, frozen price, Razorpay order id, status |
| `payments_packpayment` | a captured Razorpay payment (`pay_...`) tied to one checkout |
| `payments_packrefund` | refunds (`rfnd_...`) against a payment |
| `payments_creditgrant` | the access a payment bought — **this is what UNLOCKED reads**; `is_test` marks sandbox money |
| `payments_credituse` | every free/paid unit spent, with the resource key |
| `payments_seriesaccess` | complimentary (support-granted) series access, no money involved |
| `payments_webhookevent` | every Razorpay webhook id already processed (idempotency) |
| `payments_practiceplan`, `payments_checkout`, `payments_payment`, `payments_refund`, `payments_practiceentitlement`, `payments_practiceusage` | the legacy practice-plan billing that is no longer sold |

---

## 4. How to look at it yourself

Database name:

```bash
sudo grep "^DB_NAME=" /var/www/parikshara/shared/.env
```

Open a SQL shell:

```bash
sudo -u postgres psql "$(sudo grep -oP '(?<=^DB_NAME=).*' /var/www/parikshara/shared/.env)"
```

Common reads:

```sql
-- every series, newest first
select id, track, title, subject, price_paise, expected_tests, free_test_count, is_active
from exams_testseries order by id;

-- how many cards are filled in each series
select s.id, s.title, count(sl.exam_id) as filled, count(sl.id) as cards
from exams_testseries s left join exams_seriesslot sl on sl.series_id = s.id
group by s.id, s.title order by s.id;

-- who actually paid for which series
select c.reference, c.product, c.status, p.provider_payment_id
from payments_packcheckout c left join payments_packpayment p on p.checkout_id = c.id
where c.series_id is not null order by c.id desc;
```

Or without SQL, through Django:

```bash
sudo -u parikshara /var/www/parikshara/shared/venv/bin/python \
  /var/www/parikshara/current/manage.py shell -c "
from apps.exams.models import TestSeries
for s in TestSeries.objects.all():
    print(s.id, s.track, s.title, s.price_paise, s.slots.count())
"
```

Private files:

```bash
sudo ls -la /var/www/parikshara/shared/private_practice/
sudo du -sh /var/www/parikshara/shared/private_practice/
```
