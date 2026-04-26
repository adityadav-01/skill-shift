# 🚀 Skill Shift – AI Career Recommendation System

## 📌 Overview

Skill Shift is an intelligent web-based career assistant that helps users analyze their skills, identify skill gaps, and receive personalized job recommendations and career roadmaps.

The system is designed to guide users step-by-step toward achieving their desired career goals using data-driven insights.

---

## 🎯 Key Features

### 🔹 Skill Analysis

* Enter skills manually or select from dropdown
* Calculates job match percentage
* Shows missing skills

---

### 🔹 Career Goal Guidance

* Select a target role (e.g., Data Analyst, Web Developer)
* Displays required skills
* Provides preparation level and roadmap

---

### 🔹 CV Upload & Analysis

* Upload PDF resume
* Extracts skills automatically
* Suggests jobs based on resume

---

### 🔹 Skill Gap Analysis

* Identifies missing skills
* Prioritizes important skills

---

### 🔹 Career Roadmap Generator

* Step-by-step plan to achieve target job
* Example:

  * Learn SQL
  * Practice projects
  * Build portfolio

---

### 🔹 Resume Scoring

* Scores resume out of 100
* Suggests improvements

---

### 🔹 User Authentication

* Login & Registration system
* Stores user data using SQLite

---

### 🔹 Modern UI

* Responsive design
* Clean and interactive interface
* Bootstrap-based layout

---

## 🛠️ Technologies Used

### 🔸 Frontend

* HTML5
* CSS3
* Bootstrap 5
* JavaScript

### 🔸 Backend

* Python
* Flask

### 🔸 Libraries

* Pandas
* Scikit-learn
* pdfplumber

### 🔸 Database

* SQLite

---

## ⚙️ How It Works

1. User enters skills or uploads CV
2. System processes input using ML logic
3. Matches skills with job dataset
4. Calculates match percentage
5. Displays:

   * Job recommendations
   * Missing skills
   * Career roadmap

---

## 👨‍💻 User Flow

1. Open website
2. Register / Login
3. Choose feature:

   * Skill Analysis
   * Career Goal
   * CV Upload
4. View results
5. Follow roadmap

---

## 📂 Project Structure

```
AI_Job_Recommendation/
│
├── app.py
├── requirements.txt
├── jobs.csv
├── Procfile
│
├── templates/
├── static/
├── uploads/
```

---

## ▶️ How to Run Locally

```bash
git clone https://github.com/your-username/skill-shift.git
cd skill-shift
pip install -r requirements.txt
python app.py
```

---

## 🌐 Deployment

* This project is deployed using Render.
* Live Preview: https://skill-shift.onrender.com/register

---

## ⚠️ Limitations

* Uses static dataset (no real-time job API)
* Skill extraction is keyword-based
* SQLite not ideal for production

---

## 🚀 Future Enhancements

* PostgreSQL integration
* Real-time job data
* AI chatbot
* Course recommendations
* Mobile app

---

## 🏆 Conclusion

Skill Shift helps users understand their current skill level and guides them with a structured roadmap to achieve their career goals using AI-driven insights.

---

## 📌 Author

Aditya Kumar Yadav
GitHub: https://github.com/adityadav-01
