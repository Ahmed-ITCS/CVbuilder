import os
import re
import shutil
import subprocess
import tempfile

import pdfplumber
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file
from groq import Groq

load_dotenv()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB max upload

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
LATEX_COMPILER = None


def find_latex_compiler():
    for compiler in ["tectonic", "xelatex", "pdflatex"]:
        if shutil.which(compiler):
            return compiler
    return None


def extract_pdf_text(pdf_file) -> str:
    with pdfplumber.open(pdf_file) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages).strip()


def strip_latex_fences(text: str) -> str:
    """Remove markdown code fences that the model sometimes wraps around LaTeX."""
    text = re.sub(r"^```(?:latex|tex)?\s*\n", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n```\s*$", "", text, flags=re.MULTILINE)
    return text.strip()


def call_groq(prompt: str) -> str:
    client = Groq(api_key=GROQ_API_KEY)
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
    )
    return response.choices[0].message.content


def build_tex_prompt(latex_source: str, jd_text: str) -> str:
    return f"""You are an expert resume writer.

You have the EXACT LaTeX source of a candidate's resume. Your ONLY job is to tailor the text content to the job description by weaving in relevant keywords — do NOT touch any LaTeX formatting, commands, packages, or structure.

RULES (strict):
- Preserve every LaTeX command, macro, package, and formatting directive exactly as-is
- Only modify plain text inside the document body (job titles wording, bullet point descriptions, skills list items)
- Do NOT add, remove, or reorder sections
- Do NOT change fonts, spacing, colors, or layout commands
- Mirror keywords, tools, and terminology from the JD naturally within existing bullet points
- Keep changes minimal — if a bullet already fits the JD, leave it untouched

LATEX SOURCE:
{latex_source}

JOB DESCRIPTION:
{jd_text}

Output ONLY the modified LaTeX — no markdown fences, no explanation. Start with \\documentclass and end with \\end{{document}}.
"""


def build_initial_prompt(resume_text: str, jd_text: str) -> str:
    return f"""You are an expert resume writer and LaTeX developer.

Your task: reproduce the candidate's resume in LaTeX, preserving its EXACT structure, layout, sections, and formatting — then weave in relevant keywords and phrases from the job description naturally within the existing content.

CRITICAL RULES:
- DO NOT change the resume's layout, section order, or visual design
- DO NOT add or remove sections
- DO NOT rewrite bullet points from scratch — only rephrase or enhance them to include JD keywords where it fits naturally
- Mirror terminology from the JD (tools, skills, verbs) within the existing experience and skills sections
- The result should look identical in structure to the original; only the wording shifts slightly toward the JD

CANDIDATE RESUME:
{resume_text}

JOB DESCRIPTION:
{jd_text}

Output rules:
1. Output ONLY raw LaTeX code — no markdown fences, no explanation, no preamble text
2. Start with \\documentclass and end with \\end{{document}}
3. Use only packages available on a standard TeX Live / MiKTeX install
4. Do NOT use \\usepackage{{fontawesome}} or any icon packages unless you are certain they exist
5. Keep the same page count as the original resume
"""


def build_fix_prompt(latex_code: str, errors: str) -> str:
    return f"""The LaTeX code below failed to compile. Fix ALL errors and return the corrected LaTeX.

FAILED LATEX:
{latex_code}

COMPILER ERRORS:
{errors}

Rules:
1. Output ONLY raw LaTeX code — no markdown fences, no explanation
2. Start with \\documentclass and end with \\end{{document}}
3. Fix every error shown above
"""


def compile_latex(latex_code: str, work_dir: str):
    """
    Returns (success: bool, pdf_path: str | None, error_output: str | None)
    """
    tex_path = os.path.join(work_dir, "resume.tex")
    pdf_path = os.path.join(work_dir, "resume.pdf")

    with open(tex_path, "w", encoding="utf-8") as f:
        f.write(latex_code)

    compiler = find_latex_compiler()
    if not compiler:
        return False, None, "No LaTeX compiler found. Install tectonic: brew install tectonic"

    if compiler == "tectonic":
        cmd = ["tectonic", "--outdir", work_dir, tex_path]
    else:
        cmd = [compiler, "-interaction=nonstopmode", f"-output-directory={work_dir}", tex_path]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=work_dir)
        combined = result.stdout + "\n" + result.stderr
    except subprocess.TimeoutExpired:
        return False, None, "LaTeX compilation timed out after 90 seconds."

    if os.path.exists(pdf_path):
        return True, pdf_path, None

    # Try running twice (pdflatex sometimes needs two passes for references)
    if compiler != "tectonic":
        try:
            result2 = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=work_dir)
            combined += "\n" + result2.stdout + "\n" + result2.stderr
        except subprocess.TimeoutExpired:
            pass

    if os.path.exists(pdf_path):
        return True, pdf_path, None

    return False, None, combined


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/generate", methods=["POST"])
def generate():
    if not GROQ_API_KEY:
        return jsonify({"error": "GROQ_API_KEY not set in environment."}), 500

    resume_file = request.files.get("resume")
    jd_text = request.form.get("jd", "").strip()

    if not resume_file or not jd_text:
        return jsonify({"error": "Please upload a resume and paste the job description."}), 400

    filename = resume_file.filename.lower()
    is_tex = filename.endswith(".tex")
    is_pdf = filename.endswith(".pdf")

    if not is_tex and not is_pdf:
        return jsonify({"error": "Resume must be a .tex (Overleaf) or .pdf file."}), 400

    work_dir = tempfile.mkdtemp(prefix="cvbuilder_")
    try:
        if is_tex:
            raw_latex = resume_file.read().decode("utf-8", errors="replace")
            prompt = build_tex_prompt(raw_latex, jd_text)
            latex_code = strip_latex_fences(call_groq(prompt))
        else:
            try:
                resume_text = extract_pdf_text(resume_file)
            except Exception as e:
                return jsonify({"error": f"Could not read PDF: {e}"}), 400

            if not resume_text:
                return jsonify({"error": "Could not extract text from the PDF. Is it a scanned image?"}), 400

            prompt = build_initial_prompt(resume_text, jd_text)
            latex_code = strip_latex_fences(call_groq(prompt))

        max_retries = 3
        last_errors = ""

        for attempt in range(max_retries):
            success, pdf_path, errors = compile_latex(latex_code, work_dir)

            if success:
                return send_file(
                    pdf_path,
                    as_attachment=True,
                    download_name="tailored_resume.pdf",
                    mimetype="application/pdf",
                )

            last_errors = errors or ""

            if attempt < max_retries - 1:
                fix_prompt = build_fix_prompt(latex_code, last_errors)
                latex_code = strip_latex_fences(call_groq(fix_prompt))

        return (
            jsonify(
                {
                    "error": f"LaTeX compilation failed after {max_retries} attempts.",
                    "details": last_errors[-3000:],
                }
            ),
            500,
        )

    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
