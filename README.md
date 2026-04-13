# 🚀 ShiftAudit Backend (FastAPI + Docker)

## 📌 Overview

ShiftAudit is a **scalable audit & monitoring platform** designed to analyze, track, and optimize application performance and security.

This repository contains the **backend service built using FastAPI**, running inside Docker for consistency, scalability, and production readiness.

---

## 🏗️ Architecture

<img src="./shiftaudit_full_architecture.svg" alt="Architecture Diagram" width="100%"/>


### 🔧 Flow Summary

* Client → API → FastAPI Server
* FastAPI → Background Workers
* Workers → Scanners / Analysis Tools
* Results → Database → Response

---

## ⚙️ Tech Stack

* **Backend:** FastAPI (Python)
* **Containerization:** Docker
* **Async Processing:** Background workers
* **Database:** (Add your DB here: MongoDB / PostgreSQL)
* **Reverse Proxy:** Nginx (if used)
* **Cloud:** AWS (EC2)

## 🤖 Auto Pull Request Generator (No LLM)

ShiftAudit can generate an automated GitHub Pull Request to fix a performance issue (example: **LCP** on a route).

### Requirements

- **Project must have `gitUrl` set** (GitHub repo URL)
- Repo should already be **indexed into Chroma** (run the normal analysis flow once with `gitUrl`)
- Set env var **`GITHUB_TOKEN`** with `repo` scope (or equivalent permissions to create branches + PRs)

### API

`POST /project/auto-pr`

Body:

```json
{
  "projectId": "…",
  "route": "https://example.com/",
  "metric": "LCP",
  "dryRun": false,
  "baseBranch": "main"
}
```

Response includes `prUrl` (when `dryRun=false`) and a unified `diff`.

### How fixes are generated

This endpoint does **not** use an LLM. It applies a small set of **deterministic fix packs** based on the requested metric.

- **LCP**: Adds `priority` to the first `next/image` `<Image>` tag, or adds `fetchpriority="high"` + `loading="eager"` to the first `<img>` tag in likely relevant files.

---

## 📁 Project Structure

```bash
backend/
│── app/
│   ├── routes/        # API endpoints
│   ├── services/      # Business logic
│   ├── models/        # DB schemas
│   ├── utils/         # Helpers
│   └── main.py        # Entry point
│
│── workers/           # Background jobs
│── scripts/           # Scanner tools
│── Dockerfile
│── docker-compose.yml
│── requirements.txt
```

---

## 🐳 Running with Docker (Recommended)

### 1. Build the container

```bash
docker build -t shiftaudit-backend .
```

### 2. Run the container

```bash
docker run -d -p 8000:8000 --env-file .env shiftaudit-backend
```

---

## 🐳 Using Docker Compose (Preferred)

```bash
docker-compose up --build
```

---

## 🔌 API Docs

* Swagger: http://localhost:8000/docs
* ReDoc: http://localhost:8000/redoc

---

## 🧠 Features

* ⚡ High-performance async APIs
* 🔍 Audit & scanning pipeline
* 🧵 Background processing system
* 📊 Logging & monitoring support
* 🔐 Secure API architecture

---

## 📈 Scalability Design

* Stateless FastAPI services
* Container-based deployment
* Horizontal scaling ready
* Worker-based processing

---

## 🛡️ Security

* Environment-based configs
* Input validation (FastAPI)
* Token-based authentication
* Docker isolation

---

## 🚀 Deployment

* Dockerized for easy deployment
* Works on AWS EC2 / any cloud VM
* Can be placed behind Nginx for HTTPS

---

## 🧪 Future Improvements

* Add Redis/Celery queue
* Observability (Prometheus/Grafana)
* Rate limiting
* CI/CD pipelines

---

## 👨‍💻 Author

**Ayush Bhargava**
Software Engineer (Backend + DevOps + AI Systems)

---

## ⭐ Why This Project Matters

* Production-ready backend architecture
* Real-world system design implementation
* Docker + cloud deployment experience
* Combines backend, DevOps, and security

---
