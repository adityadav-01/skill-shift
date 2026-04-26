"""
AI Career Advisor  ·  v3.0
===========================
Premium AI-powered career intelligence platform.
New in v3:
  - Expanded job dataset (20 roles)
  - Skill gap roadmap generator (per missing skill)
  - Skill priority classification (High / Medium / Low)
  - Project suggestions engine
  - MCQ Quiz system (Python & SQL)
  - Skill progress tracker (session-based)
  - Enhanced explainability with salary & demand data
  - All existing v2 features preserved
"""

import os
import re
import json
import psycopg2
import psycopg2.extras
import datetime
import pandas as pd
import pdfplumber
from io import BytesIO
from functools import wraps

from flask import (Flask, render_template, request, redirect,
                   url_for, flash, session, jsonify, make_response)
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

# ─────────────────────────────────────────────
# App setup
# ─────────────────────────────────────────────
app = Flask(__name__)
app.secret_key = "jobai_secret_2024_v2"
UPLOAD_FOLDER = "uploads"
ALLOWED_EXTENSIONS = {"pdf"}
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["PERMANENT_SESSION_LIFETIME"] = datetime.timedelta(hours=2)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ─────────────────────────────────────────────
# PostgreSQL — connection + table bootstrap
# ─────────────────────────────────────────────
DATABASE_URL = os.environ.get("DATABpostgresql://skill_shift_db_user:FCm6yteC2Lp1tPVeNsar4VPM4qCm5Axe@dpg-d7mv9bhf9bms7387itm0-a/skill_shift_dbASE_URL")

def get_db():
    """
    Open a fresh psycopg2 connection per request.
    Uses RealDictCursor so columns are accessible by name
    (e.g. user["username"]) exactly like SQLite's Row factory.
    Render's DATABASE_URL starts with 'postgres://' but psycopg2
    requires 'postgresql://', so we fix that here.
    """
    url = DATABASE_URL
    if url and url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    conn = psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor)
    conn.autocommit = False
    return conn

def init_db():
    """Create all tables if they don't exist yet (runs once at startup)."""
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id       SERIAL PRIMARY KEY,
                username TEXT   UNIQUE NOT NULL,
                email    TEXT   UNIQUE NOT NULL,
                password TEXT   NOT NULL,
                created  TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id           SERIAL PRIMARY KEY,
                user_id      INTEGER REFERENCES users(id),
                source       TEXT,
                skills       TEXT,
                top_job      TEXT,
                top_score    INTEGER,
                resume_score INTEGER,
                created      TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS skill_progress (
                id       SERIAL PRIMARY KEY,
                user_id  INTEGER REFERENCES users(id),
                skill    TEXT    NOT NULL,
                learned  INTEGER DEFAULT 0,
                updated  TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE(user_id, skill)
            );
        """)
        conn.commit()
    finally:
        conn.close()

init_db()

# ─────────────────────────────────────────────
# Auth helpers
# ─────────────────────────────────────────────
def login_required(f):
    """Decorator — redirect to login if not authenticated."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def save_analysis(user_id, source, skills, results, score):
    """Persist an analysis record for the logged-in user."""
    if not user_id or not results:
        return
    top = results[0]
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO analyses (user_id, source, skills, top_job, top_score, resume_score) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (user_id, source, ", ".join(skills), top["title"], top["score"], score)
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"[SkillShift] save_analysis error: {e}")
    finally:
        conn.close()

# ─────────────────────────────────────────────
# Load & prepare dataset
# ─────────────────────────────────────────────
jobs = pd.read_csv("jobs.csv")

def normalize_list(s: str) -> list:
    """
    Split comma-separated string, apply synonym normalization,
    and return deduplicated lowercase list.
    NOTE: apply_synonyms is defined later in the file after SYNONYMS.
    This function is safe to call at any point after module load.
    """
    raw = [x.strip().lower() for x in str(s).split(",") if x.strip()]
    # apply_synonyms is defined after SYNONYMS dict below;
    # at call-time (not definition-time) it will be available.
    try:
        return list(dict.fromkeys(apply_synonyms(r) for r in raw))
    except NameError:
        # Fallback if called before apply_synonyms is defined (CSV loading)
        return list(dict.fromkeys(raw))

# Use a simple split for CSV loading (synonyms not needed here)
def _csv_normalize(s: str) -> list:
    return [x.strip().lower() for x in str(s).split(",") if x.strip()]

jobs["skills_list"] = jobs["Skills"].apply(_csv_normalize)
jobs["skills_str"]  = jobs["skills_list"].apply(lambda x: " ".join(x))

# ─────────────────────────────────────────────
# TF-IDF model (fit once at startup)
# ─────────────────────────────────────────────
# FIX: Use analyzer='word' with token_pattern that allows
# single-character tokens (e.g. "r", "c") AND multi-word
# skills (e.g. "machine learning" treated as one token via
# the skills_str which joins them with spaces).
# Default token_pattern r"(?u)\b\w\w+\b" silently drops
# any token shorter than 2 chars — that's why "r" caused
# an all-zero vector → NaN cosine similarity → infinite load.
vectorizer = TfidfVectorizer(
    analyzer="word",
    token_pattern=r"(?u)\b\w+\b",   # allow 1-char tokens like "r", "c"
    ngram_range=(1, 2),              # capture "machine learning" as bigram
    min_df=1,
    sublinear_tf=True,               # dampen high-frequency terms
)
job_matrix = vectorizer.fit_transform(jobs["skills_str"])

# ─────────────────────────────────────────────
# Skill keyword bank (used for CV extraction)
# ─────────────────────────────────────────────
SKILL_KEYWORDS = sorted({
    skill
    for skills in jobs["skills_list"]
    for skill in skills
} | {
    # extra common skills not necessarily in CSV
    "git", "github", "linux", "bash", "java", "c++", "c#", "ruby",
    "django", "fastapi", "nodejs", "express", "mongodb", "redis",
    "aws", "azure", "gcp", "docker", "kubernetes", "terraform",
    "tableau", "matplotlib", "seaborn", "scikit-learn", "keras",
    "pytorch", "tensorflow", "nlp", "opencv", "spark", "hadoop",
    "typescript", "vue", "angular", "svelte", "graphql", "firebase",
    "flutter", "dart", "swift", "kotlin", "android", "ios",
    "figma", "adobe xd", "photoshop", "illustrator",
    "excel", "power bi", "sql", "mysql", "postgresql",
    "python", "javascript", "html", "css", "react",
    "machine learning", "deep learning", "statistics", "pandas",
    "numpy", "scipy", "data visualization", "reporting",
    "networking", "cryptography", "ethical hacking", "firewalls",
    "ci/cd", "mlops", "rest", "api", "microservices",
    # FIX: single-letter and short programming languages
    "r", "c", "go", "rust", "scala", "perl", "lua",
    # R-specific ecosystem
    "ggplot2", "dplyr", "tidyr", "shiny", "rmarkdown", "caret",
})

# ─────────────────────────────────────────────
# Career roadmap data
# ─────────────────────────────────────────────
CAREER_DATA = {
    "data analyst": {
        "icon": "📊",
        "skills": ["python", "sql", "excel", "power bi", "pandas", "data visualization", "statistics"],
        "progression": ["Junior Data Analyst", "Data Analyst", "Senior Data Analyst", "Analytics Manager", "Data Scientist"],
        "path": [
            {"step": 1, "title": "Excel & Spreadsheets",    "desc": "Master formulas, pivot tables, and charts."},
            {"step": 2, "title": "SQL Fundamentals",         "desc": "Write queries, joins, aggregations."},
            {"step": 3, "title": "Python & Pandas",          "desc": "Data wrangling, cleaning, EDA."},
            {"step": 4, "title": "Statistics Basics",        "desc": "Descriptive stats, distributions, hypothesis testing."},
            {"step": 5, "title": "Power BI / Tableau",       "desc": "Build interactive dashboards."},
            {"step": 6, "title": "Portfolio Projects",       "desc": "Publish 2–3 end-to-end analysis projects."},
        ],
    },
    "web developer": {
        "icon": "🌐",
        "skills": ["html", "css", "javascript", "react", "git", "responsive design", "bootstrap"],
        "progression": ["Junior Web Dev", "Web Developer", "Senior Developer", "Tech Lead", "Engineering Manager"],
        "path": [
            {"step": 1, "title": "HTML & CSS",               "desc": "Semantic markup, Flexbox, Grid."},
            {"step": 2, "title": "JavaScript Fundamentals",  "desc": "ES6+, DOM, async/await."},
            {"step": 3, "title": "Responsive Design",        "desc": "Bootstrap, media queries, mobile-first."},
            {"step": 4, "title": "React",                    "desc": "Components, hooks, state management."},
            {"step": 5, "title": "Git & Version Control",    "desc": "Branching, PRs, collaboration."},
            {"step": 6, "title": "Deploy Projects",          "desc": "Host on Vercel / Netlify."},
        ],
    },
    "data scientist": {
        "icon": "🤖",
        "skills": ["python", "machine learning", "statistics", "pandas", "numpy", "deep learning", "tensorflow"],
        "progression": ["Junior Data Scientist", "Data Scientist", "Senior Data Scientist", "ML Lead", "Chief Data Officer"],
        "path": [
            {"step": 1, "title": "Python & Libraries",       "desc": "NumPy, Pandas, Matplotlib."},
            {"step": 2, "title": "Statistics & Probability", "desc": "Distributions, Bayes, regression."},
            {"step": 3, "title": "Machine Learning",         "desc": "Scikit-learn, supervised/unsupervised."},
            {"step": 4, "title": "Deep Learning",            "desc": "Neural networks, TensorFlow/PyTorch."},
            {"step": 5, "title": "Model Deployment",         "desc": "Flask APIs, Docker, cloud."},
            {"step": 6, "title": "Kaggle Competitions",      "desc": "Build a public portfolio."},
        ],
    },
    "backend developer": {
        "icon": "⚙️",
        "skills": ["python", "flask", "sql", "api", "rest", "postgresql", "docker"],
        "progression": ["Junior Backend Dev", "Backend Developer", "Senior Backend Dev", "Software Architect", "CTO"],
        "path": [
            {"step": 1, "title": "Python Fundamentals",      "desc": "OOP, modules, error handling."},
            {"step": 2, "title": "Flask / Django",           "desc": "Routing, templates, middleware."},
            {"step": 3, "title": "Databases & SQL",          "desc": "PostgreSQL, ORMs, migrations."},
            {"step": 4, "title": "REST API Design",          "desc": "CRUD, auth, versioning."},
            {"step": 5, "title": "Docker & Containers",      "desc": "Containerize and orchestrate apps."},
            {"step": 6, "title": "Deploy to Cloud",          "desc": "AWS / GCP / Heroku."},
        ],
    },
    "frontend developer": {
        "icon": "🎨",
        "skills": ["html", "css", "javascript", "react", "typescript", "figma", "ux design"],
        "progression": ["Junior Frontend Dev", "Frontend Developer", "Senior Frontend Dev", "UI Lead", "Product Engineer"],
        "path": [
            {"step": 1, "title": "HTML5 & CSS3",             "desc": "Semantic HTML, animations, variables."},
            {"step": 2, "title": "JavaScript & TypeScript",  "desc": "Types, interfaces, modern JS."},
            {"step": 3, "title": "React & Ecosystem",        "desc": "Hooks, context, React Router."},
            {"step": 4, "title": "UI/UX Principles",         "desc": "Figma, accessibility, design systems."},
            {"step": 5, "title": "Testing",                  "desc": "Jest, React Testing Library."},
            {"step": 6, "title": "Performance",              "desc": "Lazy loading, code splitting, Lighthouse."},
        ],
    },
    "machine learning engineer": {
        "icon": "🧠",
        "skills": ["python", "machine learning", "tensorflow", "pytorch", "mlops", "docker", "kubernetes"],
        "progression": ["ML Intern", "ML Engineer", "Senior ML Engineer", "ML Architect", "Head of AI"],
        "path": [
            {"step": 1, "title": "Python & Math",            "desc": "Linear algebra, calculus, probability."},
            {"step": 2, "title": "ML Algorithms",            "desc": "Regression, trees, ensembles."},
            {"step": 3, "title": "Deep Learning Frameworks", "desc": "TensorFlow, PyTorch."},
            {"step": 4, "title": "MLOps",                    "desc": "MLflow, model versioning, pipelines."},
            {"step": 5, "title": "Docker & Kubernetes",      "desc": "Containerize and scale ML services."},
            {"step": 6, "title": "Production Deployment",    "desc": "Serve models via REST APIs."},
        ],
    },
    "devops engineer": {
        "icon": "🔧",
        "skills": ["linux", "docker", "kubernetes", "ci/cd", "aws", "terraform", "bash"],
        "progression": ["Junior DevOps", "DevOps Engineer", "Senior DevOps", "Platform Engineer", "VP Engineering"],
        "path": [
            {"step": 1, "title": "Linux & Bash",             "desc": "Shell scripting, file system, processes."},
            {"step": 2, "title": "Docker",                   "desc": "Images, containers, Compose."},
            {"step": 3, "title": "CI/CD Pipelines",          "desc": "GitHub Actions, Jenkins."},
            {"step": 4, "title": "Kubernetes",               "desc": "Pods, deployments, services."},
            {"step": 5, "title": "Infrastructure as Code",   "desc": "Terraform, Ansible."},
            {"step": 6, "title": "Cloud Platforms",          "desc": "AWS / Azure / GCP certifications."},
        ],
    },
    "cybersecurity analyst": {
        "icon": "🔒",
        "skills": ["networking", "linux", "python", "ethical hacking", "firewalls", "siem", "cryptography"],
        "progression": ["Security Intern", "Security Analyst", "Senior Analyst", "Security Engineer", "CISO"],
        "path": [
            {"step": 1, "title": "Networking Fundamentals",  "desc": "TCP/IP, DNS, HTTP, OSI model."},
            {"step": 2, "title": "Linux & Command Line",     "desc": "File permissions, processes, logs."},
            {"step": 3, "title": "Python for Security",      "desc": "Scripting, automation, scanning."},
            {"step": 4, "title": "Ethical Hacking",          "desc": "Kali Linux, Metasploit, OWASP Top 10."},
            {"step": 5, "title": "SIEM & Monitoring",        "desc": "Splunk, ELK stack, alerting."},
            {"step": 6, "title": "Certifications",           "desc": "CompTIA Security+, CEH, OSCP."},
        ],
    },
}

# ─────────────────────────────────────────────
# Synonym / alias normalization map
# ─────────────────────────────────────────────
SYNONYMS = {
    # JavaScript aliases
    "js": "javascript", "node": "nodejs", "node.js": "nodejs",
    "reactjs": "react", "react.js": "react", "vuejs": "vue", "vue.js": "vue",
    "angularjs": "angular", "ts": "typescript",
    # Python aliases
    "py": "python", "sklearn": "scikit-learn", "sk-learn": "scikit-learn",
    # ML aliases
    "ml": "machine learning", "dl": "deep learning", "ai": "machine learning",
    "tf": "tensorflow", "torch": "pytorch",
    # Data aliases
    "powerbi": "power bi", "power-bi": "power bi",
    "postgres": "postgresql", "pg": "postgresql",
    "mongo": "mongodb", "nosql": "mongodb",
    # Cloud aliases
    "gcloud": "gcp", "google cloud": "gcp",
    "amazon web services": "aws", "azure cloud": "azure",
    # DevOps aliases
    "k8s": "kubernetes", "kube": "kubernetes",
    "ci cd": "ci/cd", "cicd": "ci/cd",
    # Design aliases
    "ux": "ux design", "ui": "ux design", "ui/ux": "ux design",
    "adobexd": "adobe xd",
    # Misc
    "c plus plus": "c++", "csharp": "c#", "c sharp": "c#",
    "nlp": "nlp", "natural language processing": "nlp",
    # FIX: R language — must NOT be aliased away; keep as "r"
    # but map common misspellings/variants
    "r language": "r", "r programming": "r", "r-lang": "r",
    "golang": "go", "rust lang": "rust",
}

# Core skills that carry extra weight in scoring
CORE_SKILLS = {
    "python", "javascript", "sql", "java", "react",
    "machine learning", "docker", "aws", "typescript",
}

# ─────────────────────────────────────────────
# Skill priority classification
# ─────────────────────────────────────────────
SKILL_PRIORITY = {
    # High priority — most in-demand, highest salary impact
    "high": {
        "python", "javascript", "sql", "react", "machine learning",
        "docker", "aws", "typescript", "deep learning", "kubernetes",
        "tensorflow", "pytorch", "nodejs", "postgresql", "git",
    },
    # Medium priority — valuable supporting skills
    "medium": {
        "html", "css", "flask", "django", "pandas", "numpy",
        "excel", "power bi", "tableau", "linux", "bash", "api",
        "rest", "mongodb", "redis", "azure", "gcp", "terraform",
        "scikit-learn", "statistics", "data visualization",
    },
    # Low priority — nice to have, domain-specific
    "low": {
        "figma", "adobe xd", "photoshop", "illustrator", "sketch",
        "prototyping", "wireframing", "user research", "reporting",
        "backup", "performance tuning", "dax", "jira", "agile",
    },
}

def get_skill_priority(skill: str) -> str:
    """Return 'high', 'medium', or 'low' priority for a skill."""
    s = skill.lower()
    if s in SKILL_PRIORITY["high"]:   return "high"
    if s in SKILL_PRIORITY["medium"]: return "medium"
    return "low"

# ─────────────────────────────────────────────
# Per-skill learning roadmap (gap roadmap)
# ─────────────────────────────────────────────
SKILL_ROADMAP = {
    "sql": [
        "Learn SELECT, WHERE, ORDER BY basics",
        "Practice JOINs (INNER, LEFT, RIGHT)",
        "Master GROUP BY, HAVING, aggregations",
        "Study subqueries and CTEs",
        "Build a project: sales/inventory database",
    ],
    "python": [
        "Learn variables, loops, functions",
        "Study OOP: classes, inheritance",
        "Practice with lists, dicts, comprehensions",
        "Learn file I/O and error handling",
        "Build a project: data analysis script",
    ],
    "power bi": [
        "Install Power BI Desktop",
        "Connect to Excel/CSV data sources",
        "Learn DAX formulas and measures",
        "Build interactive dashboards",
        "Publish and share reports",
    ],
    "machine learning": [
        "Study linear & logistic regression",
        "Learn decision trees and random forests",
        "Practice with scikit-learn",
        "Understand model evaluation metrics",
        "Build a project: classification or regression",
    ],
    "react": [
        "Learn JSX and component basics",
        "Understand props and state",
        "Study hooks: useState, useEffect",
        "Learn React Router for navigation",
        "Build a project: todo app or dashboard",
    ],
    "docker": [
        "Understand containers vs VMs",
        "Write your first Dockerfile",
        "Learn docker-compose for multi-service apps",
        "Practice volume mounts and networking",
        "Deploy a containerized Flask app",
    ],
    "aws": [
        "Create a free-tier AWS account",
        "Learn EC2, S3, and IAM basics",
        "Deploy a simple web app on EC2",
        "Study RDS for managed databases",
        "Explore Lambda for serverless functions",
    ],
    "tableau": [
        "Connect Tableau to a CSV dataset",
        "Build bar, line, and pie charts",
        "Create calculated fields and filters",
        "Design an interactive dashboard",
        "Publish to Tableau Public",
    ],
    "excel": [
        "Master VLOOKUP, INDEX-MATCH",
        "Learn pivot tables and pivot charts",
        "Study conditional formatting",
        "Practice data validation and formulas",
        "Build a KPI dashboard",
    ],
    "pandas": [
        "Learn DataFrame creation and indexing",
        "Practice data cleaning: nulls, duplicates",
        "Study groupby, merge, and pivot",
        "Work with time series data",
        "Build a project: EDA on a real dataset",
    ],
    "tensorflow": [
        "Understand tensors and computation graphs",
        "Build a simple neural network with Keras",
        "Train on MNIST or CIFAR-10",
        "Learn model saving and loading",
        "Deploy a model with TensorFlow Serving",
    ],
    "kubernetes": [
        "Understand pods, nodes, and clusters",
        "Deploy your first app with kubectl",
        "Learn services and ingress",
        "Study ConfigMaps and Secrets",
        "Set up a local cluster with Minikube",
    ],
    "git": [
        "Learn init, add, commit, push",
        "Practice branching and merging",
        "Understand pull requests on GitHub",
        "Study rebasing and conflict resolution",
        "Contribute to an open-source project",
    ],
    "javascript": [
        "Learn variables, functions, and DOM",
        "Study ES6+: arrow functions, destructuring",
        "Practice async/await and fetch API",
        "Learn event handling and forms",
        "Build a project: interactive web page",
    ],
    "html": [
        "Learn semantic HTML5 elements",
        "Practice forms, tables, and media",
        "Study accessibility (ARIA, alt text)",
        "Build a multi-page website",
        "Validate HTML with W3C validator",
    ],
    "css": [
        "Learn selectors, box model, flexbox",
        "Study CSS Grid for layouts",
        "Practice animations and transitions",
        "Learn responsive design with media queries",
        "Build a project: responsive landing page",
    ],
    "linux": [
        "Learn basic commands: ls, cd, grep, find",
        "Study file permissions and users",
        "Practice shell scripting with bash",
        "Learn process management: ps, kill, top",
        "Set up a LAMP/LEMP stack",
    ],
    "statistics": [
        "Study descriptive statistics: mean, median, std",
        "Learn probability distributions",
        "Practice hypothesis testing (t-test, chi-square)",
        "Study correlation and regression",
        "Apply stats to a real dataset in Python",
    ],
    "deep learning": [
        "Understand neural network architecture",
        "Learn backpropagation and optimizers",
        "Build CNNs for image classification",
        "Study RNNs and LSTMs for sequences",
        "Build a project: image or text classifier",
    ],
    "typescript": [
        "Learn types, interfaces, and enums",
        "Study generics and utility types",
        "Convert a JS project to TypeScript",
        "Learn TypeScript with React",
        "Configure tsconfig.json",
    ],
    "flask": [
        "Build a basic Flask app with routes",
        "Learn Jinja2 templates",
        "Study Flask forms and validation",
        "Connect Flask to SQLite/PostgreSQL",
        "Deploy Flask app to Heroku/Render",
    ],
    "django": [
        "Understand MTV architecture",
        "Build models and run migrations",
        "Create views and URL patterns",
        "Use Django admin panel",
        "Build a REST API with DRF",
    ],
    "nlp": [
        "Learn tokenization and text preprocessing",
        "Study TF-IDF and word embeddings",
        "Practice with NLTK and spaCy",
        "Build a text classifier",
        "Explore transformers with Hugging Face",
    ],
    "data visualization": [
        "Learn Matplotlib basics",
        "Study Seaborn for statistical plots",
        "Practice Plotly for interactive charts",
        "Design effective dashboards",
        "Build a project: visual EDA report",
    ],
}

def generate_skill_gap_roadmap(missing_skills: list) -> list:
    """
    Generate a step-by-step learning roadmap for missing skills.
    Returns list of dicts: {skill, priority, steps, project}.
    """
    roadmap = []
    # Sort by priority: high first
    priority_order = {"high": 0, "medium": 1, "low": 2}
    sorted_missing = sorted(
        missing_skills,
        key=lambda s: priority_order.get(get_skill_priority(s), 2)
    )
    for skill in sorted_missing[:6]:  # cap at 6 skills
        steps = SKILL_ROADMAP.get(skill, [
            f"Study {skill} fundamentals",
            f"Practice {skill} with hands-on exercises",
            f"Build a small project using {skill}",
            f"Review {skill} documentation",
            f"Apply {skill} in a portfolio project",
        ])
        roadmap.append({
            "skill":    skill,
            "priority": get_skill_priority(skill),
            "steps":    steps,
        })
    return roadmap

# ─────────────────────────────────────────────
# Project suggestions engine
# ─────────────────────────────────────────────
PROJECT_SUGGESTIONS = {
    "data analyst":           ["Sales Dashboard in Power BI", "Customer Churn Analysis in Python", "SQL Sales Report Automation", "Excel KPI Tracker"],
    "data scientist":         ["House Price Prediction (Regression)", "Sentiment Analysis on Twitter Data", "Customer Segmentation (K-Means)", "Fraud Detection System"],
    "machine learning engineer": ["ML Model API with Flask", "AutoML Pipeline with scikit-learn", "Real-time Prediction Service", "Model Monitoring Dashboard"],
    "web developer":          ["Portfolio Website with React", "E-commerce Frontend", "Blog Platform with Node.js", "Weather App with API"],
    "backend developer":      ["REST API with Flask + PostgreSQL", "Authentication System with JWT", "Task Manager API", "File Upload Service"],
    "frontend developer":     ["React Dashboard UI", "Animated Landing Page", "Component Library", "Dark Mode Toggle App"],
    "full stack developer":   ["Full Stack Todo App", "Social Media Clone", "E-commerce Platform", "Real-time Chat App"],
    "devops engineer":        ["CI/CD Pipeline with GitHub Actions", "Dockerized Microservices", "Kubernetes Deployment", "Infrastructure with Terraform"],
    "cybersecurity analyst":  ["Network Scanner in Python", "Password Strength Checker", "Log Analysis Tool", "Vulnerability Assessment Report"],
    "ai engineer":            ["Chatbot with Transformers", "Image Classification API", "NLP Text Summarizer", "Recommendation System"],
    "data engineer":          ["ETL Pipeline with Airflow", "Data Lake on AWS S3", "Kafka Streaming Pipeline", "Spark Data Processing"],
}

def get_project_suggestions(goal: str, user_skills: list) -> list:
    """Return 3 project suggestions for a career goal."""
    key = goal.lower()
    suggestions = PROJECT_SUGGESTIONS.get(key, [
        f"Build a {goal} portfolio project",
        f"Create a {goal} demo application",
        f"Contribute to open-source {goal} projects",
    ])
    return suggestions[:3]

# ─────────────────────────────────────────────
# MCQ Quiz data
# ─────────────────────────────────────────────
QUIZ_DATA = {
    "python": [
        {
            "q": "What is the output of: print(type([]))?",
            "options": ["<class 'list'>", "<class 'array'>", "<class 'tuple'>", "<class 'dict'>"],
            "answer": 0,
            "explanation": "[] creates an empty list. type([]) returns <class 'list'>."
        },
        {
            "q": "Which keyword is used to define a function in Python?",
            "options": ["func", "define", "def", "function"],
            "answer": 2,
            "explanation": "Python uses 'def' to define functions."
        },
        {
            "q": "What does len([1, 2, 3]) return?",
            "options": ["2", "3", "4", "1"],
            "answer": 1,
            "explanation": "len() returns the number of items. The list has 3 items."
        },
        {
            "q": "Which of these is a mutable data type in Python?",
            "options": ["tuple", "string", "list", "int"],
            "answer": 2,
            "explanation": "Lists are mutable — you can change their contents after creation."
        },
        {
            "q": "What is the correct way to open a file for reading?",
            "options": ["open('f', 'w')", "open('f', 'r')", "open('f', 'a')", "open('f', 'x')"],
            "answer": 1,
            "explanation": "'r' mode opens a file for reading (default mode)."
        },
    ],
    "sql": [
        {
            "q": "Which SQL clause filters rows AFTER grouping?",
            "options": ["WHERE", "HAVING", "FILTER", "GROUP"],
            "answer": 1,
            "explanation": "HAVING filters groups after GROUP BY. WHERE filters rows before grouping."
        },
        {
            "q": "What does SELECT DISTINCT do?",
            "options": ["Sorts results", "Returns unique rows", "Counts rows", "Joins tables"],
            "answer": 1,
            "explanation": "DISTINCT removes duplicate rows from the result set."
        },
        {
            "q": "Which JOIN returns all rows from both tables?",
            "options": ["INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL OUTER JOIN"],
            "answer": 3,
            "explanation": "FULL OUTER JOIN returns all rows from both tables, with NULLs where no match."
        },
        {
            "q": "What does COUNT(*) return?",
            "options": ["Sum of values", "Number of rows", "Average value", "Max value"],
            "answer": 1,
            "explanation": "COUNT(*) counts all rows including NULLs."
        },
        {
            "q": "Which keyword removes duplicate groups in GROUP BY?",
            "options": ["UNIQUE", "DISTINCT", "GROUP BY itself handles it", "HAVING"],
            "answer": 2,
            "explanation": "GROUP BY automatically groups unique combinations of the specified columns."
        },
    ],
    "javascript": [
        {
            "q": "Which keyword declares a block-scoped variable?",
            "options": ["var", "let", "const", "Both let and const"],
            "answer": 3,
            "explanation": "Both 'let' and 'const' are block-scoped. 'var' is function-scoped."
        },
        {
            "q": "What does === check in JavaScript?",
            "options": ["Value only", "Type only", "Value and type", "Reference"],
            "answer": 2,
            "explanation": "=== is strict equality — checks both value AND type."
        },
        {
            "q": "What is the output of: typeof null?",
            "options": ["'null'", "'undefined'", "'object'", "'boolean'"],
            "answer": 2,
            "explanation": "typeof null returns 'object' — a known JavaScript quirk."
        },
        {
            "q": "Which method adds an element to the end of an array?",
            "options": ["push()", "pop()", "shift()", "unshift()"],
            "answer": 0,
            "explanation": "push() adds one or more elements to the end of an array."
        },
        {
            "q": "What does async/await help with?",
            "options": ["Loops", "Asynchronous code", "DOM manipulation", "Type checking"],
            "answer": 1,
            "explanation": "async/await makes asynchronous (Promise-based) code easier to read and write."
        },
    ],
}

def get_quiz(topic: str) -> list:
    """Return quiz questions for a topic."""
    return QUIZ_DATA.get(topic.lower(), [])

# ─────────────────────────────────────────────
# Helper utilities
# ─────────────────────────────────────────────
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def apply_synonyms(skill: str) -> str:
    """Map aliases/typos to canonical skill names."""
    return SYNONYMS.get(skill.lower().strip(), skill.lower().strip())


def normalize_list(s: str) -> list:
    """
    Split comma-separated string, apply synonym normalization,
    and return deduplicated lowercase list.
    """
    raw = [x.strip().lower() for x in str(s).split(",") if x.strip()]
    return list(dict.fromkeys(apply_synonyms(r) for r in raw))


def extract_text_from_pdf(filepath: str) -> str:
    """Extract all text from a PDF file using pdfplumber."""
    text = ""
    try:
        with pdfplumber.open(filepath) as pdf:
            for page in pdf.pages:
                text += page.extract_text() or ""
    except Exception as e:
        print(f"PDF extraction error: {e}")
    return text.lower()


def extract_skills_from_text(text: str) -> list:
    """
    Extract known skills from raw text using keyword matching.
    Handles multi-word skills (e.g. 'machine learning') correctly.
    Also applies synonym normalization.
    """
    found = set()
    for skill in SKILL_KEYWORDS:
        if " " in skill:
            if skill in text:
                found.add(skill)
        else:
            if re.search(r"\b" + re.escape(skill) + r"\b", text):
                found.add(skill)
    # Also scan for synonyms in text
    for alias, canonical in SYNONYMS.items():
        if " " in alias:
            if alias in text:
                found.add(canonical)
        else:
            if re.search(r"\b" + re.escape(alias) + r"\b", text):
                found.add(canonical)
    return list(found)


# ─────────────────────────────────────────────
# Core recommendation engine  (enhanced v3)
# ─────────────────────────────────────────────
def hybrid_score(user_skills_list: list) -> list:
    """
    Hybrid recommendation:
      60% TF-IDF cosine similarity  (semantic)
      25% exact skill overlap
      15% core-skill bonus

    BUG FIXES in v3:
      - Zero-vector guard: when all tokens are OOV (e.g. input "r"),
        TF-IDF produces a zero vector → cosine similarity is NaN/0.
        We detect this and fall back to overlap-only scoring.
      - NaN guard: np.nan_to_num applied to similarity array.
      - Score clamped to [0, 100] with max() + min().
      - tfidf_ok flag adjusts weights when semantic score is unavailable.
    """
    if not user_skills_list:
        return []

    import numpy as np

    user_str  = " ".join(user_skills_list)
    user_set  = set(user_skills_list)
    user_core = user_set & CORE_SKILLS

    # ── TF-IDF transform with zero-vector / OOV detection ──
    tfidf_ok = False
    sims     = [0.0] * len(jobs)
    try:
        user_vec = vectorizer.transform([user_str])
        # A zero vector means every token was out-of-vocabulary
        # (e.g. single-char "r" with old default token_pattern)
        if user_vec.nnz > 0:                        # nnz = non-zero elements
            raw_sims = cosine_similarity(user_vec, job_matrix)[0]
            sims     = np.nan_to_num(raw_sims, nan=0.0, posinf=0.0, neginf=0.0)
            tfidf_ok = True
        else:
            print(f"[SkillShift] Zero vector for input: {user_skills_list!r} — using overlap fallback")
    except Exception as e:
        print(f"[SkillShift] TF-IDF error: {e} — using overlap fallback")

    results = []
    for i, row in jobs.iterrows():
        job_skills = row["skills_list"]
        job_set    = set(job_skills)

        # ── Exact skill overlap (25%) ──────────────────────
        matched = list(user_set & job_set)
        overlap = (len(matched) / len(job_set)) * 100 if job_set else 0

        # ── Semantic TF-IDF similarity (60%) ───────────────
        semantic = float(sims[i]) * 100

        # ── Core-skill bonus (15%) ─────────────────────────
        job_core_needed = job_set & CORE_SKILLS
        core_matched    = user_core & job_core_needed
        core_bonus      = (len(core_matched) / len(job_core_needed)) * 100 \
                          if job_core_needed else 50

        # ── Hybrid final score ─────────────────────────────
        if tfidf_ok:
            final = round(0.60 * semantic + 0.25 * overlap + 0.15 * core_bonus)
        else:
            # Fallback: no semantic signal → weight overlap + core only
            final = round(0.70 * overlap + 0.30 * core_bonus)

        final = max(0, min(final, 100))   # clamp to [0, 100]

        missing     = list(job_set - user_set)
        top_missing = missing[:3]

        # ── Eligibility classification ─────────────────────
        if final >= 75:
            band, band_class, band_icon = "High",   "success", "✅"
        elif final >= 50:
            band, band_class, band_icon = "Medium",  "warning", "⚠️"
        else:
            band, band_class, band_icon = "Low",     "danger",  "❌"

        # ── Explainability ─────────────────────────────────
        if core_matched:
            reason = (f"Strong match — you know core skill(s): "
                      f"{', '.join(sorted(core_matched))}.")
        elif matched:
            reason = (f"You already know {', '.join(matched[:3])}"
                      f"{'…' if len(matched) > 3 else ''}.")
        elif not tfidf_ok:
            reason = ("Matched by skill overlap. Add more skills for richer AI recommendations.")
        else:
            reason = "Your overall skill profile is semantically similar to this role."

        # ── Confidence label ───────────────────────────────
        if final >= 80:   confidence = "Very High"
        elif final >= 65: confidence = "High"
        elif final >= 50: confidence = "Moderate"
        elif final >= 35: confidence = "Low"
        else:             confidence = "Very Low"

        results.append({
            "title":        row["Job_Title"],
            "category":     row.get("Category", "General"),
            "description":  row.get("Description", ""),
            "salary":       row.get("Salary_Range", ""),
            "demand":       row.get("Demand", ""),
            "semantic":     int(semantic),
            "overlap":      int(overlap),
            "core_bonus":   int(core_bonus),
            "score":        final,
            "matched":      matched,
            "missing":      missing,
            "top_missing":  top_missing,
            "eligible":     band,
            "band_class":   band_class,
            "band_icon":    band_icon,
            "reason":       reason,
            "confidence":   confidence,
        })

    return sorted(results, key=lambda x: x["score"], reverse=True)


# ─────────────────────────────────────────────
# Resume scoring  (structured v2)
# ─────────────────────────────────────────────
def resume_score(user_skills: list) -> tuple:
    """
    Score 0–100 and return structured feedback dict with:
      strengths, weaknesses, suggestions
    """
    n          = len(user_skills)
    user_set   = set(user_skills)
    has_core   = bool(user_set & CORE_SKILLS)

    # ── Component scores ───────────────────────────────────
    quantity_score  = min(n * 7, 35)          # up to 35 pts
    diversity_score = 20 if n >= 6 else (12 if n >= 4 else 5)
    core_score      = 25 if has_core else 8
    breadth_score   = 20 if n >= 9 else (12 if n >= 6 else (6 if n >= 4 else 0))

    total = min(quantity_score + diversity_score + core_score + breadth_score, 100)

    # ── Structured feedback ────────────────────────────────
    strengths    = []
    weaknesses   = []
    suggestions  = []

    if has_core:
        core_found = sorted(user_set & CORE_SKILLS)
        strengths.append(f"Core skills present: {', '.join(core_found)}")
    if n >= 6:
        strengths.append(f"Good skill breadth ({n} skills detected)")
    if n >= 9:
        strengths.append("Diverse skill set — strong for multi-role matching")

    if not has_core:
        weaknesses.append("No core skills found (Python, JS, SQL, React, etc.)")
    if n < 4:
        weaknesses.append(f"Only {n} skill(s) detected — profile is thin")
    if n < 6:
        weaknesses.append("Skill breadth below average for competitive roles")

    if not has_core:
        suggestions.append("Add at least one core skill: Python, JavaScript, SQL, or React")
    if n < 6:
        suggestions.append("Aim for 6+ skills to unlock more job matches")
    if total >= 75:
        suggestions.append("Focus on certifications and portfolio projects next")
    elif total >= 50:
        suggestions.append("Fill your top skill gaps to move from Medium → High eligibility")
    else:
        suggestions.append("Pick one domain (e.g. Data or Web) and build depth first")

    # Legacy flat list for backward compat with templates
    feedback_flat = []
    for s in strengths:
        feedback_flat.append(f"✅ {s}")
    for w in weaknesses:
        feedback_flat.append(f"⚠️ {w}")
    for sg in suggestions:
        feedback_flat.append(f"💡 {sg}")

    feedback_structured = {
        "strengths":   strengths,
        "weaknesses":  weaknesses,
        "suggestions": suggestions,
    }

    return total, feedback_flat, feedback_structured


# ─────────────────────────────────────────────
# PDF text report generator
# ─────────────────────────────────────────────
def build_text_report(user_skills, results, score, feedback_structured, source):
    """Generate a plain-text report string for download."""
    lines = [
        "=" * 60,
        "  Skill Shift — Eligibility & Recommendation Report",
        f"  Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"  Source: {source}",
        "=" * 60,
        "",
        f"RESUME SCORE: {score}/100",
        "",
        "YOUR SKILLS:",
        "  " + ", ".join(user_skills),
        "",
        "STRENGTHS:",
    ]
    for s in feedback_structured.get("strengths", []):
        lines.append(f"  + {s}")
    lines += ["", "WEAKNESSES:"]
    for w in feedback_structured.get("weaknesses", []):
        lines.append(f"  - {w}")
    lines += ["", "SUGGESTIONS:"]
    for sg in feedback_structured.get("suggestions", []):
        lines.append(f"  > {sg}")
    lines += ["", "-" * 60, "TOP JOB MATCHES:", ""]
    for i, job in enumerate(results[:5], 1):
        lines += [
            f"{i}. {job['title']}  [{job['eligible']} — {job['score']}%]",
            f"   Category : {job['category']}",
            f"   Matched  : {', '.join(job['matched']) or 'None'}",
            f"   Missing  : {', '.join(job['top_missing']) or 'None'}",
            f"   Why      : {job['reason']}",
            "",
        ]
    lines += ["=" * 60, "  Skill Shift · AI-powered · 100% local", "=" * 60]
    return "\n".join(lines)


# ─────────────────────────────────────────────
# Routes — Auth
# ─────────────────────────────────────────────
@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("home"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm  = request.form.get("confirm", "")

        if not all([username, email, password, confirm]):
            flash("All fields are required.", "danger")
            return redirect(url_for("register"))
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return redirect(url_for("register"))
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(url_for("register"))

        hashed = generate_password_hash(password)
        conn = get_db()
        try:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO users (username, email, password) VALUES (%s, %s, %s)",
                (username, email, hashed)
            )
            conn.commit()
            flash("Account created! Please log in.", "success")
            return redirect(url_for("login"))
        except psycopg2.errors.UniqueViolation:
            conn.rollback()
            flash("Username or email already exists.", "danger")
            return redirect(url_for("register"))
        except Exception as e:
            conn.rollback()
            print(f"[SkillShift] register error: {e}")
            flash("An error occurred. Please try again.", "danger")
            return redirect(url_for("register"))
        finally:
            conn.close()

    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("home"))
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password   = request.form.get("password", "")

        conn = get_db()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM users WHERE username = %s OR email = %s",
                (identifier, identifier)
            )
            user = cur.fetchone()
        finally:
            conn.close()

        if user and check_password_hash(user["password"], password):
            session.permanent = True
            session["user_id"]  = user["id"]
            session["username"] = user["username"]
            flash(f"Welcome back, {user['username']}! 👋", "success")
            return redirect(url_for("home"))
        else:
            flash("Invalid credentials. Please try again.", "danger")
            return redirect(url_for("login"))

    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    flash("You've been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM analyses WHERE user_id = %s ORDER BY created DESC LIMIT 10",
            (session["user_id"],)
        )
        history = cur.fetchall()
    finally:
        conn.close()
    return render_template("dashboard.html", history=history)


# ─────────────────────────────────────────────
# Routes — Core app
# ─────────────────────────────────────────────
@app.route("/")
def home():
    goals = list(CAREER_DATA.keys())
    all_skills = sorted(SKILL_KEYWORDS)
    return render_template("index.html", goals=goals, all_skills=all_skills)


@app.route("/recommend", methods=["POST"])
def recommend():
    # Accept skills from either the hidden tag-input field or a plain text field
    user_input = request.form.get("skills", "").strip()

    # Strip all whitespace-only tokens and commas
    user_skills = normalize_list(user_input)
    # Remove any empty strings that slipped through
    user_skills = [s for s in user_skills if s]

    if not user_skills:
        flash("Please enter at least one skill before analyzing.", "warning")
        return redirect(url_for("home"))

    results     = hybrid_score(user_skills)
    score, feedback, feedback_structured = resume_score(user_skills)

    # Store in session for recent analysis banner
    session["last_analysis"] = {
        "source": "Skills Input",
        "skills": user_skills,
        "score":  score,
        "top":    results[0]["title"] if results else "—",
    }

    # Persist if logged in
    save_analysis(session.get("user_id"), "Skills Input", user_skills, results, score)

    # Generate skill gap roadmap for top job's missing skills
    top_missing_skills = results[0]["missing"][:5] if results else []
    gap_roadmap = generate_skill_gap_roadmap(top_missing_skills)

    # Annotate user skills with priority
    skills_with_priority = [
        {"skill": s, "priority": get_skill_priority(s)} for s in user_skills
    ]

    return render_template(
        "result.html",
        jobs=results,
        resume_score=score,
        feedback=feedback,
        feedback_structured=feedback_structured,
        user_skills=user_skills,
        skills_with_priority=skills_with_priority,
        gap_roadmap=gap_roadmap,
        source="Skills Input",
    )


@app.route("/goal", methods=["POST"])
def goal():
    goal_input   = request.form.get("goal", "").strip().lower()
    skills_input = request.form.get("goal_skills", "").strip()

    if goal_input not in CAREER_DATA:
        flash(f"Career goal '{goal_input}' not found. Try: {', '.join(CAREER_DATA.keys())}", "danger")
        return redirect(url_for("home"))

    data         = CAREER_DATA[goal_input]
    required     = data["skills"]
    path         = data["path"]
    icon         = data["icon"]
    progression  = data.get("progression", [])
    user_skills  = normalize_list(skills_input) if skills_input else []

    matched      = list(set(user_skills) & set(required))
    missing      = list(set(required) - set(user_skills))
    match_pct    = round((len(matched) / len(required)) * 100) if required else 0

    if match_pct >= 75:
        readiness_class, readiness_label = "success", "Ready to Apply"
    elif match_pct >= 50:
        readiness_class, readiness_label = "warning", "Almost There"
    else:
        readiness_class, readiness_label = "danger",  "Keep Learning"

    return render_template(
        "goal.html",
        goal=goal_input.title(),
        icon=icon,
        match=match_pct,
        matched=matched,
        missing=missing,
        top_missing=missing[:3],
        path=path,
        required=required,
        user_skills=user_skills,
        readiness_class=readiness_class,
        readiness_label=readiness_label,
        progression=progression,
        gap_roadmap=generate_skill_gap_roadmap(missing[:5]),
        projects=get_project_suggestions(goal_input, user_skills),
    )


@app.route("/upload", methods=["POST"])
def upload():
    file = request.files.get("cv")
    if not file or file.filename == "":
        flash("Please select a PDF file to upload.", "warning")
        return redirect(url_for("home"))
    if not allowed_file(file.filename):
        flash("Only PDF files are supported.", "danger")
        return redirect(url_for("home"))

    filename = secure_filename(file.filename)
    filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
    file.save(filepath)

    text        = extract_text_from_pdf(filepath)
    user_skills = extract_skills_from_text(text)

    if not user_skills:
        flash("No recognizable skills found in your CV. Try entering skills manually.", "warning")
        return redirect(url_for("home"))

    results                          = hybrid_score(user_skills)
    score, feedback, feedback_structured = resume_score(user_skills)

    session["last_analysis"] = {
        "source": f"CV: {filename}",
        "skills": user_skills,
        "score":  score,
        "top":    results[0]["title"] if results else "—",
    }
    save_analysis(session.get("user_id"), f"CV: {filename}", user_skills, results, score)

    # Generate skill gap roadmap for top job's missing skills
    top_missing_skills = results[0]["missing"][:5] if results else []
    gap_roadmap = generate_skill_gap_roadmap(top_missing_skills)

    # Annotate user skills with priority
    skills_with_priority = [
        {"skill": s, "priority": get_skill_priority(s)} for s in user_skills
    ]

    return render_template(
        "result.html",
        jobs=results,
        resume_score=score,
        feedback=feedback,
        feedback_structured=feedback_structured,
        user_skills=user_skills,
        skills_with_priority=skills_with_priority,
        gap_roadmap=gap_roadmap,
        source=f"CV: {filename}",
    )


# ─────────────────────────────────────────────
# Routes — Download report
# ─────────────────────────────────────────────
@app.route("/download_report", methods=["POST"])
def download_report():
    """Generate and serve a plain-text report."""
    skills_raw  = request.form.get("skills", "")
    source      = request.form.get("source", "Manual Input")
    user_skills = normalize_list(skills_raw)

    if not user_skills:
        flash("No skills to generate report from.", "warning")
        return redirect(url_for("home"))

    results                          = hybrid_score(user_skills)
    score, _, feedback_structured    = resume_score(user_skills)
    report_text                      = build_text_report(
        user_skills, results, score, feedback_structured, source
    )

    response = make_response(report_text)
    response.headers["Content-Disposition"] = "attachment; filename=skillshift_report.txt"
    response.headers["Content-Type"]        = "text/plain; charset=utf-8"
    return response


# ─────────────────────────────────────────────
# Routes — API
# ─────────────────────────────────────────────
@app.route("/api/skills")
def api_skills():
    """Return skill list for autocomplete (JSON)."""
    q = request.args.get("q", "").lower().strip()
    if q:
        matches = [s for s in SKILL_KEYWORDS if q in s][:15]
    else:
        matches = list(SKILL_KEYWORDS)[:50]
    return jsonify(matches)


# ─────────────────────────────────────────────
# Routes — Quiz
# ─────────────────────────────────────────────
@app.route("/quiz")
def quiz():
    """Quiz selection page."""
    topics = list(QUIZ_DATA.keys())
    return render_template("quiz.html", topics=topics)


@app.route("/quiz/<topic>")
def quiz_topic(topic):
    """Serve quiz questions for a topic."""
    questions = get_quiz(topic)
    if not questions:
        flash(f"No quiz available for '{topic}'.", "warning")
        return redirect(url_for("quiz"))
    return render_template("quiz_topic.html", topic=topic.title(), questions=questions)


@app.route("/quiz/submit", methods=["POST"])
def quiz_submit():
    """Score a submitted quiz."""
    topic     = request.form.get("topic", "").lower()
    questions = get_quiz(topic)
    if not questions:
        return redirect(url_for("quiz"))

    score   = 0
    results = []
    for i, q in enumerate(questions):
        user_ans = request.form.get(f"q{i}", "-1")
        try:
            user_ans_int = int(user_ans)
        except ValueError:
            user_ans_int = -1
        correct = (user_ans_int == q["answer"])
        if correct:
            score += 1
        results.append({
            "question":    q["q"],
            "options":     q["options"],
            "user_answer": user_ans_int,
            "correct_ans": q["answer"],
            "correct":     correct,
            "explanation": q["explanation"],
        })

    pct   = round((score / len(questions)) * 100)
    level = "Expert" if pct >= 80 else ("Intermediate" if pct >= 50 else "Beginner")

    return render_template(
        "quiz_result.html",
        topic=topic.title(),
        score=score,
        total=len(questions),
        pct=pct,
        level=level,
        results=results,
    )


# ─────────────────────────────────────────────
# Routes — Skill Progress Tracker
# ─────────────────────────────────────────────
@app.route("/progress")
@login_required
def progress():
    """Show skill progress tracker for logged-in user."""
    user_id = session["user_id"]
    # Get all skills the user has ever tracked
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT skill, learned FROM skill_progress WHERE user_id = %s ORDER BY skill",
            (user_id,)
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    tracked = {r["skill"]: r["learned"] for r in rows}
    # Suggest skills to track based on CORE_SKILLS + popular skills
    suggested = sorted(CORE_SKILLS | SKILL_PRIORITY["high"])

    learned_count = sum(1 for v in tracked.values() if v)
    total_count   = len(tracked)
    pct           = round((learned_count / total_count) * 100) if total_count else 0

    return render_template(
        "progress.html",
        tracked=tracked,
        suggested=suggested,
        learned_count=learned_count,
        total_count=total_count,
        pct=pct,
    )


@app.route("/progress/toggle", methods=["POST"])
@login_required
def progress_toggle():
    """Toggle a skill as learned/not learned."""
    skill   = request.form.get("skill", "").strip().lower()
    learned = int(request.form.get("learned", 0))
    if not skill:
        return jsonify({"error": "No skill provided"}), 400

    user_id = session["user_id"]
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO skill_progress (user_id, skill, learned, updated)
               VALUES (%s, %s, %s, NOW())
               ON CONFLICT (user_id, skill)
               DO UPDATE SET learned = EXCLUDED.learned, updated = NOW()""",
            (user_id, skill, learned)
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"[SkillShift] progress_toggle error: {e}")
        return jsonify({"error": "Database error"}), 500
    finally:
        conn.close()
    return jsonify({"ok": True, "skill": skill, "learned": learned})


# ─────────────────────────────────────────────
if __name__ == "__main__":
    app.run(debug=True)
