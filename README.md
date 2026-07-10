# CV Builder

A web app that uses AI to tailor your CV to a job description. Upload your existing CV (PDF), paste a job posting, and get a rewritten CV compiled as a professional PDF via LaTeX.

## How it works

1. Upload your CV as a PDF
2. Paste the job description
3. The app extracts your CV text, sends it to Groq (LLaMA 3.3 70B) with the job description, and receives a tailored LaTeX CV
4. The LaTeX is compiled to PDF and returned for download

## Requirements

- Python 3.9+
- A LaTeX compiler: [Tectonic](https://tectonic-typesetting.github.io/) (recommended), `xelatex`, or `pdflatex`
- A [Groq API key](https://console.groq.com/)

## Setup

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file:

```
GROQ_API_KEY=your_api_key_here
```

## Run

```bash
flask run
```

Then open [http://localhost:5000](http://localhost:5000).
