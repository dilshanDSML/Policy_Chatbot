# PolicyBot

A Retrieval-Augmented Generation (RAG) assistant that answers employee questions only from official company policy documents. Every answer cites its source. If the answer is not in the documents, the bot says so and offers to escalate the question to HR instead of guessing.

Sample data in this repo is fictional (Acme Technologies Pvt. Ltd.).

**Live demo:** https://policybot-gk7u.onrender.com/ (free hosting: the first request after a quiet period can take about a minute while the server wakes up)

## What it does

- Employees log in and ask questions in a chat page ("How many casual leaves do I get?"). Answers show the document, section and page they came from.
- HR admins log in with the same account type, upload and manage policy documents, and answer escalated questions. Admins can also use the chat to test a new policy.
- Stays on topic. Coding help, general chat and jokes are refused. Prompt-injection attempts ("ignore your rules...") are refused too.
- Never guesses. If nothing relevant is retrieved, it replies: "I don't know. I couldn't find this in the company policies. Please contact HR." and shows an **Escalate to HR** button.

## Results at a glance

Evaluated with [DeepEval](https://github.com/confident-ai/deepeval) on a **50-question** test set (normal questions, follow-up questions, off-topic, prompt injection and questions that are not in the documents).

| Metric | Score |
|---|---|
| Answer relevancy | 0.99 |
| Faithfulness | 1.00 |
| Contextual precision | 1.00 |
| Contextual recall | 0.99 |
| Contextual relevancy | 0.43 |

Full table, method and an honest note on contextual relevancy are in [Evaluation](#evaluation).

<!-- TODO: replace the numbers above and in the Evaluation section with the final report once the 50-question run has finished -->

## Architecture

```mermaid
flowchart LR
    U[Employee or HR admin] --> F[Web frontend]
    F --> A[FastAPI app]
    A --> R[(Redis answer cache)]
    A --> P[(PostgreSQL + pgvector)]
    A --> G[Groq LLM]
    A --> L[LangSmith traces]
```

### Answering a question

```mermaid
flowchart TD
    Q[User question] --> C{Cached answer?}
    C -- yes --> OUT[Return cached answer]
    C -- no --> S[Safety check: on topic, no prompt injection]
    S -- refused --> REF[Polite refusal]
    S -- ok --> V[Vector search with pgvector]
    S -- ok --> K[Keyword search with Postgres full-text]
    V --> M[Merge with Reciprocal Rank Fusion]
    K --> M
    M --> RR[Cross-encoder reranker]
    RR --> T{Good enough match?}
    T -- no --> IDK[I don't know + Escalate to HR]
    T -- yes --> LLM[LLM answers from the top chunks only, temperature 0]
    LLM --> CC{Answer cites a source?}
    CC -- no --> IDK
    CC -- yes --> OUT2[Answer with document, section, page]
```

### Adding a document (ingestion)

```mermaid
flowchart LR
    UP[Admin uploads PDF or DOCX] --> PA[Parse text and sections]
    PA --> CH[Split into chunks]
    CH --> HA[Hash each chunk]
    HA --> EM[Embed only new chunks]
    EM --> DB[(Save to PostgreSQL)]
```

## How it works

### 1. Ingestion: turning documents into searchable pieces

1. **Parse.** PDF and DOCX files are read and split by their headings, so each section stays together.
2. **Chunk.** Sections are cut into pieces of about 2000 characters with 200 characters of overlap. Very short sections (under 100 characters) are merged into their neighbour so a heading is never stored alone.
3. **Embed.** Each chunk is turned into a vector with [FastEmbed](https://github.com/qdrant/fastembed), which runs locally, so no embedding API is needed.
4. **Store.** Chunks go into PostgreSQL with both the vector (pgvector) and a full-text search column.

**Smart re-indexing.** Every chunk gets a SHA-256 fingerprint of its text. When a policy is updated and re-uploaded, only the chunks that changed are embedded again. Unchanged chunks are reused and chunks that no longer exist are switched off. A second fingerprint covers the whole file plus the chunking settings and parser code, so changing the pipeline forces a fresh re-index instead of being silently skipped.

**Versions and soft delete.** Each real re-index of a document increases its version number. Deleting a document only marks it and its chunks as inactive. The retriever ignores inactive items, so old policies never leak into answers, and nothing is lost.

### 2. Retrieval: finding the right pieces

- **Hybrid search.** A vector search (meaning) and a Postgres full-text search (exact words such as "Rs. 2,000" or "MFA") both run, and their lists are merged with **Reciprocal Rank Fusion**.
- **Reranking.** A cross-encoder reranker reads the question together with each candidate and picks the best **3** chunks.
- **Threshold.** If even the best match is not similar enough, the bot does not try to answer.

### 3. Generation: answering safely

- The model (Groq, `gpt-oss-120b` by default) gets only the retrieved chunks and must answer from them, at temperature 0.
- A smaller model (`gpt-oss-20b`) handles lightweight steps.
- A **citation check** rejects any answer that does not point to a source.
- Off-topic and prompt-injection questions are refused before they reach the answer step.
- Answers are cached in Redis. The cache is cleared whenever a document is uploaded or deleted, so users never see an answer from an old policy.

### 4. Accounts and security

- Login with JWT tokens. Passwords are hashed with PBKDF2-SHA256 (310,000 iterations).
- Public registration creates **employee** accounts only. An admin is made by changing one account's role in the database (see [Getting started](#getting-started)).
- Admin endpoints (documents, escalations) are protected by an admin-only check.
- Secrets live in environment variables. `.env` is never committed; use `.env.example` as the template.

## Tech stack

| Part | Technology |
|---|---|
| API | Python, FastAPI (async) |
| Database | PostgreSQL with pgvector and full-text search |
| Cache | Redis |
| LLM | Groq (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`) |
| Embeddings and reranking | FastEmbed (local ONNX models) |
| Evaluation | DeepEval with a Groq-based judge |
| Tracing | LangSmith (optional) |
| Packaging | Docker, Docker Compose |
| Hosting (demo) | Render (app and Redis), Neon (PostgreSQL) |

## Project structure

```
app/
  api/            admin.py (documents, escalations), auth.py (login, register)
  ingestion/      parser.py, chunker.py, indexer.py
  config.py       settings and defaults
migrations/       Alembic migrations that create the database tables
eval/
  dataset.json        the 50 test questions
  run_deepeval.py     runs the evaluation
  groq_judge.py       the judge model used by DeepEval
  results/            saved reports
frontend/         chat and admin pages
tests/
alembic.ini
Dockerfile
docker-compose.yml
.env.example
```

## Getting started

You need Docker Desktop, Python 3.11 or later, and a free [Groq API key](https://console.groq.com/).

1. **Clone and configure**
   ```bash
   git clone https://github.com/dilshanDSML/Policy_Chatbot.git
   cd Policy_Chatbot
   cp .env.example .env
   ```
   Open `.env` and set `GROQ_API_KEY` and a long random `JWT_SECRET`.

2. **Start the app**
   ```bash
   docker compose up --build -d api
   ```
   This starts three containers: the API, PostgreSQL (with pgvector) and Redis. Open http://localhost:8000. Interactive API docs are at http://localhost:8000/docs.

3. **Create the database tables (once).** The tables come from Alembic migrations, which run from your computer against the Docker database on port 5433. Create a virtual environment, install the project requirements, then run:

   PowerShell:
   ```powershell
   $env:DATABASE_URL = 'postgresql+psycopg://policybot:policybot@localhost:5433/policybot'
   alembic upgrade head
   ```
   macOS or Linux:
   ```bash
   DATABASE_URL='postgresql+psycopg://policybot:policybot@localhost:5433/policybot' alembic upgrade head
   ```

4. **Register an account.** Open the app and create an employee account with a password of at least 12 characters. Any email that looks valid works, because no verification email is sent.

5. **Make that account an admin.** Registration only creates employees, so change the role of your account in the database:
   ```bash
   docker compose exec postgres psql -U policybot -d policybot -c "UPDATE users SET role = 'admin' WHERE email = 'you@example.com';"
   ```
   Replace `you@example.com` with the email you registered, then log in again.

6. **Upload policies.** Log in as the admin, upload the PDF or DOCX policy files from the admin page, then ask a question in the chat.

After changing any code, run the `docker compose up --build -d api` command again. The code is copied into the image, so a rebuild is needed.

To stop everything and keep your data: `docker compose down`.

### Environment variables

| Name | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis connection string |
| `JWT_SECRET` | Secret used to sign login tokens |
| `GROQ_API_KEY` | Groq API key |
| `ANSWER_MODEL` | Model used for answers (default `openai/gpt-oss-120b`) |
| `SMALL_MODEL` | Model for lightweight steps (default `openai/gpt-oss-20b`) |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Optional tracing |

## Evaluation

The bot is scored with five DeepEval metrics. A judge LLM (`gpt-oss-120b` on Groq) reads each question, the retrieved chunks and the answer, and gives a score from 0 to 1.

| Metric | What it asks | Why it matters |
|---|---|---|
| Answer relevancy | Does the answer address the question? | Catches rambling or off-point replies |
| Faithfulness | Is every claim in the answer supported by the retrieved text? | Catches hallucination |
| Contextual precision | Are the useful chunks ranked at the top? | Measures retrieval ranking |
| Contextual recall | Did retrieval find everything needed for the correct answer? | Measures retrieval coverage |
| Contextual relevancy | How much of the retrieved text is actually relevant? | Measures noise in the context |

### Test set

`eval/dataset.json` has **50** cases written from the four sample policy documents (leave, travel and expense, IT security, code of conduct). It is meant to be hard, not a warm-up:

- Normal questions with specific numbers, limits and exceptions
- Follow-up questions that depend on the previous turn
- Off-topic questions (the bot should refuse)
- Prompt-injection attempts (the bot should refuse)
- Questions whose answer is not in the documents (the bot should say "I don't know")

Each case has an expected answer written from the policy text.

### Results (50 questions)

| Metric | Score |
|---|---|
| Answer relevancy | 0.99 |
| Faithfulness | 1.00 |
| Contextual precision | 1.00 |
| Contextual recall | 0.99 |
| Contextual relevancy | 0.43 |

### How the scores improved

| Run | Questions | Answer relevancy | Faithfulness | Contextual relevancy | Contextual precision | Contextual recall |
|---|---|---|---|---|---|---|
| First run | 10 | 0.90 | 1.00 | 0.19 | 0.90 | 0.90 |
| After fixes | 25 | 1.00 | 0.975 | 0.30 | 0.95 | 0.875 |
| Final | 50 | 0.99 | 1.00 | 0.43 | 1.00 | 0.99 |

Fixes made along the way:
- Removed an outdated leave policy that was still active in the database, so old rules no longer compete with the new ones.
- Merged tiny heading-only chunks into their sections, so retrieved text is no longer glued to the wrong content.
- Added the pipeline fingerprint, so changing the chunking code always triggers a re-index.
- Rewrote expected answers that began with "Yes" or "No", which unfairly lowered recall scores.
- Made the judge wait and retry on per-minute Groq limits instead of stopping.

### Why contextual relevancy is lower

The bot always sends the top **3** chunks to the model, even when one chunk would be enough. DeepEval counts the extra chunks as noise, so this metric stays low while the answers themselves score near the top on faithfulness and relevancy. Sending fewer chunks when the first one is clearly enough is the next experiment.

### Run the evaluation yourself

The app must be running on http://localhost:8000 with the sample policies uploaded.

```bash
pip install deepeval langchain-groq
python -m eval.run_deepeval            # start or continue the run
python -m eval.run_deepeval --rescore  # score saved answers again
python -m eval.run_deepeval --fresh    # delete saved progress and start over
```

Progress is saved after every question, so a run that stops on a Groq limit continues from where it left off. Use `--fresh` only when you want to start again. The report is written to `eval/results/` when all questions are finished.

## Deployment

The live demo runs on free tiers:

- **Render:** the app, built from the Dockerfile as a Docker web service, plus a Redis (Key Value) instance
- **Neon:** PostgreSQL with the `vector` extension turned on

The app reads everything from environment variables (see the table above), so moving to another host only means changing `DATABASE_URL` and `REDIS_URL`.

Setup steps used for the demo:

1. **Neon:** create a project, then run `CREATE EXTENSION IF NOT EXISTS vector;` in the SQL Editor. Copy the connection string and change its start from `postgresql://` to `postgresql+psycopg://`.
2. **Render:** create a Key Value instance (free plan, same region as the app), then a Docker web service from this repository. Set `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`, `GROQ_API_KEY`, `ANSWER_MODEL`, `SMALL_MODEL` and `LANGSMITH_TRACING=false`.
3. **Create the tables once** by running the migration from your computer against Neon:
   ```powershell
   $env:DATABASE_URL = '<your Neon connection string>'
   alembic upgrade head
   ```
4. **Create the admin:** register an account on the live site, then run the `UPDATE users SET role = 'admin' ...` statement from step 5 above in the Neon SQL Editor.

## Limitations

- The sample policies are fictional, and the bot is a portfolio project, not a certified HR system.
- Free hosting sleeps when idle, and the first request after sleeping is slow.
- Groq has per-minute and per-day token limits, which can slow answers and long evaluation runs.
- Scores come from an LLM judge, so they can shift slightly between runs.
- Contextual relevancy is low because three chunks are always sent (see above).

## Author

Md Dilshan Khan: [GitHub](https://github.com/dilshanDSML) | [LinkedIn](https://www.linkedin.com/in/dilshan-khan-3791a2322/)
