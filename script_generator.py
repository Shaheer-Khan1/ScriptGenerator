import os
import re
import json
import time
from typing import List, Optional, Tuple

import requests


def _load_api_key() -> str:
    """
    Load OPENAI_API_KEY from environment. If missing, attempt to load from a .env
    file in the current working directory or this module's folder, then re-check.
    """
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if key:
        return key

    # Try loading from .env
    def _load_dotenv(dotenv_path: str) -> None:
        if not os.path.isfile(dotenv_path):
            return
        try:
            with open(dotenv_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    if "=" in s:
                        k, v = s.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k and v and k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass

    cwd = os.getcwd()
    here = os.path.dirname(os.path.abspath(__file__))
    for p in [os.path.join(cwd, ".env"), os.path.join(here, ".env")]:
        _load_dotenv(p)

    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "OPENAI_API_KEY not set. Set it in your environment or .env file before running."
        )
    return key


def _clean_source_text(text: str) -> str:
    # Remove bracketed placeholders like [music], [applause], etc.
    text = re.sub(r"\[[^\]]+\]", " ", text)
    # Normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _get_token_encoder():
    try:
        import tiktoken  # type: ignore
        try:
            return tiktoken.get_encoding("o200k_base")
        except Exception:
            return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def _count_tokens(text: str) -> int:
    enc = _get_token_encoder()
    if enc is None:
        # Fallback rough estimate: ~4 chars per token
        return max(1, len(text) // 4)
    return len(enc.encode(text))


def chunk_text_by_tokens(text: str, max_input_tokens: int) -> List[str]:
    # If tiktoken available, split on sentence boundaries while respecting token limits
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: List[str] = []
    current: List[str] = []

    def current_tokens() -> int:
        return _count_tokens(" ".join(current))

    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if _count_tokens(s) > max_input_tokens:
            # Extremely long sentence; hard split by characters
            hard = _hard_split(s, max_input_tokens)
            for piece in hard:
                if current and current_tokens() + _count_tokens(piece) > max_input_tokens:
                    chunks.append(" ".join(current).strip())
                    current = []
                current.append(piece)
            continue

        if current and current_tokens() + _count_tokens(s) > max_input_tokens:
            chunks.append(" ".join(current).strip())
            current = []
        current.append(s)

    if current:
        chunks.append(" ".join(current).strip())
    return chunks


def _hard_split(text: str, max_input_tokens: int) -> List[str]:
    # Approximate split by characters using token->char ratio 1:4 when encoder missing
    enc = _get_token_encoder()
    if enc is None:
        approx_chars = max(1, max_input_tokens * 4)
        return [text[i : i + approx_chars] for i in range(0, len(text), approx_chars)]
    # If we have encoder, split on word boundaries while respecting token budget
    words = text.split()
    parts: List[str] = []
    cur: List[str] = []
    for w in words:
        candidate = (" ".join(cur + [w])).strip()
        if _count_tokens(candidate) > max_input_tokens:
            if cur:
                parts.append(" ".join(cur))
                cur = [w]
            else:
                parts.append(w)
                cur = []
        else:
            cur.append(w)
    if cur:
        parts.append(" ".join(cur))
    return parts


def _call_openai_chat(model: str, system: str, user: str, max_tokens: int, temperature: float = 0.7) -> str:
    api_key = _load_api_key()
    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    for attempt in range(1, 6):
        try:
            resp = requests.post(url, headers=headers, data=json.dumps(payload), timeout=60)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()
        except requests.exceptions.HTTPError as e:
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * attempt)
                continue
            raise
        except Exception:
            time.sleep(1.5 * attempt)
    raise RuntimeError("OpenAI API call failed after retries")


DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


def rewrite_captions_text(raw_text: str, topic_hint: Optional[str] = None,
                          model: str = DEFAULT_MODEL,
                          max_input_tokens: int = 2200,
                          max_output_tokens: int = 3500) -> str:
    """
    Rewrite captions into a fresh, original script with the same context but
    different phrasing to reduce copyright risk. Avoid placeholders.
    Chunking keeps within token limits.
    """
    cleaned = _clean_source_text(raw_text)
    total_tokens = _count_tokens(cleaned)
    print(f"   • Total input tokens (approx): {total_tokens}")
    chunks = chunk_text_by_tokens(cleaned, max_input_tokens)
    print(f"   • Created {len(chunks)} chunk(s) (max_input_tokens={max_input_tokens})")

    system_prompt = (
        "You are a professional scriptwriter. Rewrite the user's transcript into a new,"
        " original narration that preserves the exact story, order of ideas, and factual"
        " content, but uses distinctly different wording to reduce copyright risk."
        " Do not include any placeholders like [music], [applause], [intro], or scene"
        " directions. Maintain approximately the SAME length as the source (within ±5%)"
        " for each portion you rewrite. Keep the sequence of points intact. Avoid copying"
        " any phrase of 8+ consecutive words from the source. Maintain an uplifting,"
        " motivating, and believing (faith-affirming) tone appropriate for inspirational"
        " content."
    )

    if topic_hint:
        system_prompt += f" Maintain tone suitable for: {topic_hint}."

    out_parts: List[str] = []
    for idx, ch in enumerate(chunks, 1):
        ch_tokens = _count_tokens(ch)
        user_prompt = (
            "Rewrite this portion into polished narration, avoiding any placeholders or"
            " stage notes. Preserve meaning exactly, keep the same sequence, and match"
            " the length within ±10%. Improve clarity and flow, remove redundancies, and"
            " keep terminology accurate."
            f"\n\nChunk {idx} of {len(chunks)}:\n" + ch
        )
        # Aim output token cap to roughly match the input size (±10% window is guided by prompt)
        input_tokens = ch_tokens
        # Aim slightly above input to allow rephrasing without truncation
        target_cap = min(max_output_tokens, max(200, int(input_tokens * 1.05)))
        print(f"     - Chunk {idx}/{len(chunks)}: in_tokens≈{input_tokens}, out_cap≈{target_cap}")
        piece = _call_openai_chat(
            model=model,
            system=system_prompt,
            user=user_prompt,
            max_tokens=target_cap,
            temperature=0.2,
        )
        out_parts.append(piece)
        print(f"       ✓ Received tokens≈{_count_tokens(piece)}")

    # Join and lightly tidy spacing
    final_text = "\n\n".join(out_parts)
    final_text = re.sub(r"\s+", " ", final_text)
    final_text = re.sub(r"\n{3,}", "\n\n", final_text)
    final_text = final_text.replace(" \n", "\n").replace("\n ", "\n").strip()
    print(f"   • Final output tokens (approx): {_count_tokens(final_text)}")
    return final_text


def generate_scripts_for_folder(captions_folder: str, output_folder: str,
                                topic_hint: Optional[str] = None,
                                model: str = DEFAULT_MODEL,
                                skip_existing: bool = True) -> Tuple[int, int]:
    """
    Process all caption files in a folder and write rewritten scripts.
    Returns (num_success, num_failed).
    """
    if not os.path.isdir(captions_folder):
        raise FileNotFoundError(f"Folder not found: {captions_folder}")

    os.makedirs(output_folder, exist_ok=True)

    success = 0
    failed = 0

    # Map video_id -> original title from corresponding videos_@Channel file
    id_to_title: dict = {}
    try:
        base = os.path.basename(captions_folder)
        if base.startswith("OriginalCaptions_@"):
            channel_tag = base.replace("OriginalCaptions_@", "@")
            videos_file = os.path.join(os.path.dirname(captions_folder), f"videos_{channel_tag}.txt")
            if os.path.isfile(videos_file):
                print(f"   • Loading titles from {videos_file}")
                with open(videos_file, "r", encoding="utf-8") as vf:
                    for raw_line in vf:
                        line = raw_line.rstrip("\r\n")
                        if line.lstrip().startswith("# --- Previously downloaded videos ---"):
                            break
                        if not line.strip() or line.lstrip().startswith("#"):
                            continue
                        m = re.search(r"https?://www\.youtube\.com/watch\?v=([\w-]{11})", line)
                        if not m:
                            continue
                        vid = m.group(1)
                        title = None
                        if " | " in line:
                            parts = line.split(" | ")
                            if len(parts) >= 2:
                                title = parts[1].strip()
                        id_to_title[vid] = title or vid
    except Exception as e:
        print(f"   • Could not load titles: {e}")

    def _sanitize_filename(name: str) -> str:
        name = re.sub(r"[\\/:*?\"<>|]", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        return name[:120]

    def _generate_short_title(text: str, model_name: str) -> str:
        try:
            sys = (
                "You generate concise, compelling video titles. Keep it uplifting,"
                " motivating, and faith-affirming."
            )
            usr = (
                "From the following narration, create a short YouTube title (5-10 words),"
                " no punctuation except spaces and hyphens. No quotes.\n\n" + text[:2000]
            )
            title = _call_openai_chat(model=model_name, system=sys, user=usr, max_tokens=20, temperature=0.4)
            title = title.replace("\n", " ").strip().strip('"').strip("'")
            return _sanitize_filename(title) or "Untitled"
        except Exception:
            return "Untitled"

    for name in os.listdir(captions_folder):
        if not (name.startswith("captions_") and name.endswith(".txt")):
            continue
        video_id = name[9:-4]
        original_title = id_to_title.get(video_id, video_id)
        
        # If skipping, check for any existing regenerated file for this id
        if skip_existing:
            existing = [fn for fn in os.listdir(output_folder) if fn.endswith(f"_{video_id}.txt")]
            if existing:
                print(f"- Skip existing: {existing[0]}")
                continue

        in_path = os.path.join(captions_folder, name)
        try:
            print(f"\n➡️  Processing {in_path}")
            with open(in_path, "r", encoding="utf-8") as f:
                raw = f.read()
            if not raw.strip():
                raise ValueError("Input captions are empty")
            rewritten = rewrite_captions_text(raw, topic_hint=topic_hint, model=model)
            gen_title = _generate_short_title(rewritten, model)
            safe_orig = _sanitize_filename(original_title)
            safe_gen = gen_title
            out_filename = f"{safe_orig}_Regenerated_{safe_gen}_{video_id}.txt"
            out_path = os.path.join(output_folder, out_filename)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(rewritten + "\n")
            success += 1
            print(f"✅ Wrote {out_path}")
        except Exception as e:
            failed += 1
            err_path = os.path.join(output_folder, f"script_{video_id}.error.txt")
            try:
                with open(err_path, "w", encoding="utf-8") as ef:
                    ef.write(str(e))
            except Exception:
                pass
            print(f"❌ Failed {in_path}: {e} -> {err_path}")

        # Gentle pacing to respect rate limits
        time.sleep(0.7)

    return success, failed


def generate_for_channels_root(root_dir: str = ".") -> None:
    """
    Convenience wrapper: find both channel caption folders and generate outputs.
    
    Looks for folders named like OriginalCaptions_@ChannelName and creates
    RewrittenScripts_@ChannelName with rewritten results.
    """
    for name in os.listdir(root_dir):
        if not name.startswith("OriginalCaptions_@"):
            continue
        captions_folder = os.path.join(root_dir, name)
        output_folder = os.path.join(root_dir, name.replace("OriginalCaptions_@", "RewrittenScripts_@"))
        print(f"\n📝 Generating scripts for {captions_folder} -> {output_folder}")
        try:
            ok, fail = generate_scripts_for_folder(captions_folder, output_folder)
            print(f"✅ Done: {ok} files, ❌ Failed: {fail}")
        except Exception as e:
            print(f"❌ Error: {e}")


