import yt_dlp
import requests
import time
import re
import os
import json
import html
from urllib.parse import urlparse, parse_qs

# ---------------------------
# Utilities
# ---------------------------
def extract_video_id(url: str) -> str:
    url = url.strip()
    parsed = urlparse(url)
    if parsed.netloc.endswith("youtu.be"):
        return parsed.path.lstrip("/").split("?")[0]
    if "watch" in parsed.path:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0]
    parts = parsed.path.split("/")
    for p in parts[::-1]:
        if p and len(p) >= 6:
            return p
    return parsed.path.strip("/").split("/")[-1]


def clean_vtt(vtt_text: str) -> str:
    lines = vtt_text.splitlines()
    out_lines = []
    for line in lines:
        s = line.strip()
        if not s or s.upper() == "WEBVTT":
            continue
        if re.match(r"^\d+$", s):
            continue
        if "-->" in s:
            continue
        s = re.sub(r"<[^>]+>", "", s)
        s = html.unescape(s)
        if s:
            out_lines.append(s)
    return " ".join(out_lines).strip()


def parse_xml_subs(xml_text: str) -> str:
    try:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml_text)
        texts = []
        for t in root.iter("text"):
            txt = "".join(t.itertext()) if t is not None else ""
            txt = html.unescape(txt).strip()
            if txt:
                texts.append(txt)
        if texts:
            return " ".join(texts)
    except Exception:
        pass
    return None


def parse_json_subs(json_text: str) -> str:
    try:
        data = json.loads(json_text)
    except Exception:
        return None
    pieces = []
    if isinstance(data, dict) and "events" in data:
        for ev in data["events"]:
            segs = ev.get("segs") or []
            for seg in segs:
                if isinstance(seg, dict) and seg.get("utf8"):
                    pieces.append(seg["utf8"].strip())
        if pieces:
            return " ".join(pieces)
    return None


def parse_subtitle_content(text: str, content_type: str = "") -> str:
    t = text.strip()
    ct = (content_type or "").lower()
    if "vtt" in ct or t.startswith("WEBVTT") or "-->" in t:
        return clean_vtt(text)
    if t.startswith("<"):
        return parse_xml_subs(text)
    if t.startswith("{") or t.startswith("["):
        return parse_json_subs(text)
    return text


# ---------------------------
# Caption formatter
# ---------------------------
def format_captions(raw_text: str, max_line_length: int = 80) -> str:
    """
    Turn raw captions into readable paragraphs:
    - Fix spacing
    - Break into sentences
    - Wrap lines to max length
    """
    # Normalize spaces
    text = re.sub(r"\s+", " ", raw_text).strip()

    # Split into sentences
    sentences = re.split(r'(?<=[.!?]) +', text)

    # Wrap into lines
    lines, current = [], ""
    for sentence in sentences:
        if len(current) + len(sentence) + 1 <= max_line_length:
            current += (" " if current else "") + sentence
        else:
            lines.append(current.strip())
            current = sentence
    if current:
        lines.append(current.strip())

    return "\n\n".join(lines)


# ---------------------------
# Main function
# ---------------------------
def get_captions_to_file(url: str, lang: str = "en", retries: int = 6, delay: int = 4):
    video_id = extract_video_id(url) or "video"
    filename = f"captions_{video_id}.txt"

    ydl_opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [lang],
        "subtitlesformat": "vtt",
        "quiet": True,
        "no_warnings": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        return False, f"yt-dlp failed: {e}"

    subs_url = None
    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    manual_langs = sorted(list(subs.keys()))
    auto_langs = sorted(list(auto.keys()))

    # 1) Exact requested
    if subs.get(lang):
        subs_url = subs[lang][0].get("url"); source = "manual"; translate = False
    elif auto.get(lang):
        subs_url = auto[lang][0].get("url"); source = "auto"; translate = False
    else:
        # 2) Any English variant (en-GB, en-US, etc.)
        en_variant = next((k for k in manual_langs if k.startswith("en")), None)
        if en_variant:
            subs_url = subs[en_variant][0].get("url"); source = "manual"; translate = False
        else:
            en_variant = next((k for k in auto_langs if k.startswith("en")), None)
            if en_variant:
                subs_url = auto[en_variant][0].get("url"); source = "auto"; translate = False
            else:
                # 3) Fallback: take first available language and request translation to English via tlang=en
                fallback_lang = manual_langs[0] if manual_langs else (auto_langs[0] if auto_langs else None)
                if fallback_lang:
                    if fallback_lang in subs:
                        subs_url = subs[fallback_lang][0].get("url"); source = "manual"; translate = True
                    else:
                        subs_url = auto[fallback_lang][0].get("url"); source = "auto"; translate = True
                else:
                    subs_url = None; source = None; translate = False

    if not subs_url:
        return False, (
            "No captions found | "
            f"requested='{lang}', manual={manual_langs}, auto={auto_langs}"
        )

    last_error = None
    for attempt in range(1, retries + 1):
        try:
            # Add translation hint if needed (YouTube timedtext supports '&tlang=en')
            fetch_url = subs_url
            if 'translate' in locals() and translate and 'tlang=' not in fetch_url:
                fetch_url = fetch_url + ("&tlang=en" if "?" in fetch_url else "?tlang=en")

            r = requests.get(fetch_url, timeout=30)
            r.raise_for_status()
            raw = parse_subtitle_content(r.text, r.headers.get("Content-Type", ""))
            if raw:
                formatted = format_captions(raw)
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(formatted + "\n")
                return True, os.path.abspath(filename)
            else:
                snippet = (r.text or "")[:200].replace("\n", " ")
                return False, (
                    "Caption file downloaded but appears empty/malformed | "
                    f"content_type='{r.headers.get('Content-Type','')}', "
                    f"len={len(r.text) if r.text is not None else 0}, "
                    f"snippet='{snippet}', source='{source}', translated={'yes' if ('translate' in locals() and translate) else 'no'}"
                )
        except requests.exceptions.Timeout:
            last_error = f"Request timeout (attempt {attempt}/{retries})"
            if attempt < retries:
                time.sleep(delay)
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "?"
            ctype = e.response.headers.get("Content-Type", "") if e.response is not None else ""
            text_len = len(e.response.text) if getattr(e, "response", None) is not None and e.response.text is not None else 0
            if status == 403:
                return False, (
                    "Access denied (403) - Maybe restricted | "
                    f"ctype='{ctype}', body_len={text_len}"
                )
            elif status == 404:
                return False, (
                    "Caption file not found (404) | "
                    f"ctype='{ctype}', body_len={text_len}"
                )
            else:
                last_error = (
                    f"HTTP error {status} (attempt {attempt}/{retries}) | "
                    f"ctype='{ctype}', body_len={text_len}"
                )
                if attempt < retries:
                    time.sleep(delay)
        except requests.exceptions.ConnectionError:
            last_error = f"Connection error (attempt {attempt}/{retries})"
            if attempt < retries:
                time.sleep(delay)
        except Exception as e:
            last_error = f"Unexpected error: {str(e)} (attempt {attempt}/{retries}) | url='{subs_url}', source='{source}', translated={'yes' if ('translate' in locals() and translate) else 'no'}"
            if attempt < retries:
                time.sleep(delay)
    
    return False, f"Failed after {retries} attempts. Last error: {last_error} | url='{subs_url}', source='{source}', manual={manual_langs}, auto={auto_langs}, translated={'yes' if ('translate' in locals() and translate) else 'no'}"


# ---------------------------
# Batch processing functions
# ---------------------------
def get_processed_videos(folder_path):
    """Get list of already processed video IDs from caption files."""
    if not os.path.exists(folder_path):
        return set()
    
    processed = set()
    try:
        for filename in os.listdir(folder_path):
            if filename.startswith("captions_") and filename.endswith(".txt"):
                # Extract video ID from filename: captions_VIDEO_ID.txt
                vid_id = filename[9:-4]  # Remove 'captions_' and '.txt'
                processed.add(vid_id)
    except Exception as e:
        print(f"Warning: Error reading processed videos from {folder_path}: {e}")
    
    return processed


def batch_download_captions(video_list_file, channel_name):
    """Download captions for all videos in a list file."""
    if not os.path.exists(video_list_file):
        print(f"❌ Video list file not found: {video_list_file}")
        return False
    
    # Create folder for captions
    caption_folder = f"OriginalCaptions_{channel_name}"
    if not os.path.exists(caption_folder):
        os.makedirs(caption_folder)
        print(f"📁 Created folder: {caption_folder}")
    
    # Get already processed videos
    processed_videos = get_processed_videos(caption_folder)
    
    # Read video list
    video_urls = []
    try:
        with open(video_list_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                
                # Parse format: DATE | TITLE | URL or just URL
                if " | " in line:
                    parts = line.split(" | ")
                    if len(parts) >= 3:
                        url = parts[2]
                        video_urls.append(url)
                else:
                    # Old format - just URL
                    if "youtube.com/watch" in line:
                        video_urls.append(line)
    except Exception as e:
        print(f"❌ Error reading video list: {e}")
        return False
    
    if not video_urls:
        print("❌ No video URLs found in the file.")
        return False
    
    # Filter out already processed videos
    new_videos = []
    for url in video_urls:
        vid_id = extract_video_id(url)
        if vid_id not in processed_videos:
            new_videos.append(url)
    
    total_videos = len(video_urls)
    already_done = len(processed_videos)
    new_count = len(new_videos)
    
    print(f"\n📊 Caption Download Summary:")
    print(f"Total videos in list: {total_videos}")
    print(f"Already processed: {already_done}")
    print(f"New videos to process: {new_count}")
    
    if new_count == 0:
        print("✅ All videos already have captions!")
        return True
    
    # Ask for confirmation
    proceed = input(f"\nDownload captions for {new_count} new videos? (y/N): ").strip().lower()
    if proceed not in ['y', 'yes']:
        print("⏹️ Caption download cancelled.")
        return False
    
    # Download captions
    successful = 0
    failed = 0
    
    print(f"\n🚀 Starting caption download...")
    print(f"Saving to: {os.path.abspath(caption_folder)}")
    
    for i, url in enumerate(new_videos, 1):
        vid_id = extract_video_id(url)
        caption_file = os.path.join(caption_folder, f"captions_{vid_id}.txt")
        
        print(f"\n[{i}/{new_count}] Processing: {url}")
        
        try:
            # Use a modified version that saves directly to the target folder
            success, message = get_captions_to_file_custom(url, caption_file)
            
            if success:
                print(f"✅ Saved: {caption_file}")
                successful += 1
            else:
                print(f"❌ Failed: {message}")
                failed += 1
                
        except Exception as e:
            print(f"❌ Error processing {url}: {e}")
            failed += 1
    
    print(f"\n🎉 Caption Download Complete!")
    print(f"✅ Successful: {successful}")
    print(f"❌ Failed: {failed}")
    print(f"📁 Captions saved in: {os.path.abspath(caption_folder)}")
    
    return True


def get_captions_to_file_custom(url: str, output_file: str, lang: str = "en", retries: int = 6, delay: int = 4):
    """
    Modified version that saves to a custom file path.
    """
    ydl_opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [lang],
        "subtitlesformat": "vtt",
        "quiet": True,
        "no_warnings": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        return False, f"yt-dlp failed: {e}"

    subs_url = None
    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    manual_langs = sorted(list(subs.keys()))
    auto_langs = sorted(list(auto.keys()))

    # 1) Exact requested
    if subs.get(lang):
        subs_url = subs[lang][0].get("url"); source = "manual"; translate = False
    elif auto.get(lang):
        subs_url = auto[lang][0].get("url"); source = "auto"; translate = False
    else:
        # 2) Any English variant (en-GB, en-US, etc.)
        en_variant = next((k for k in manual_langs if k.startswith("en")), None)
        if en_variant:
            subs_url = subs[en_variant][0].get("url"); source = "manual"; translate = False
        else:
            en_variant = next((k for k in auto_langs if k.startswith("en")), None)
            if en_variant:
                subs_url = auto[en_variant][0].get("url"); source = "auto"; translate = False
            else:
                # 3) Fallback: take first available language and request translation to English via tlang=en
                fallback_lang = manual_langs[0] if manual_langs else (auto_langs[0] if auto_langs else None)
                if fallback_lang:
                    if fallback_lang in subs:
                        subs_url = subs[fallback_lang][0].get("url"); source = "manual"; translate = True
                    else:
                        subs_url = auto[fallback_lang][0].get("url"); source = "auto"; translate = True
                else:
                    subs_url = None; source = None; translate = False

    if not subs_url:
        return False, (
            "No captions found | "
            f"requested='{lang}', manual={manual_langs}, auto={auto_langs}"
        )

    for attempt in range(1, retries + 1):
        try:
            fetch_url = subs_url
            if 'translate' in locals() and translate and 'tlang=' not in fetch_url:
                fetch_url = fetch_url + ("&tlang=en" if "?" in fetch_url else "?tlang=en")
            r = requests.get(fetch_url, timeout=30)
            r.raise_for_status()
            raw = parse_subtitle_content(r.text, r.headers.get("Content-Type", ""))
            if raw:
                formatted = format_captions(raw)
                with open(output_file, "w", encoding="utf-8") as f:
                    f.write(formatted + "\n")
                return True, output_file
            else:
                snippet = (r.text or "")[:200].replace("\n", " ")
                return False, (
                    "Caption file downloaded but appears empty/malformed | "
                    f"content_type='{r.headers.get('Content-Type','')}', "
                    f"len={len(r.text) if r.text is not None else 0}, "
                    f"snippet='{snippet}', source='{source}', translated={'yes' if ('translate' in locals() and translate) else 'no'}"
                )
        except requests.exceptions.Timeout:
            if attempt < retries:
                time.sleep(delay)
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "?"
            ctype = e.response.headers.get("Content-Type", "") if e.response is not None else ""
            text_len = len(e.response.text) if getattr(e, "response", None) is not None and e.response.text is not None else 0
            if status in (403, 404):
                return False, f"HTTP {status} | ctype='{ctype}', body_len={text_len}"
            if attempt < retries:
                time.sleep(delay)
        except Exception as e:
            if attempt < retries:
                time.sleep(delay)
    return False, f"Failed to fetch captions after {retries} attempts | url='{subs_url}', source='{source}', manual={manual_langs}, auto={auto_langs}"


# ---------------------------
# CLI
# ---------------------------
if __name__ == "__main__":
    print("🎬 YouTube Caption Downloader")
    print("=" * 40)
    print("Choose an option:")
    print("1. Download captions for a single video")
    print("2. Batch download from video list files")
    print("3. Exit")
    print("-" * 40)
    
    while True:
        choice = input("\nEnter your choice (1/2/3): ").strip()
        
        if choice == "1":
            # Single video mode
            video_url = input("Enter YouTube video URL: ").strip()
            if video_url:
                ok, message = get_captions_to_file(video_url)
                if ok:
                    print(f"\n✅ Captions saved to {message}")
                else:
                    print(f"\n❌ {message}")
            break
            
        elif choice == "2":
            # Batch mode
            print("\n📥 Batch Caption Download")
            print("-" * 40)
            
            # Find existing video list files
            video_files = []
            try:
                for file in os.listdir("."):
                    if file.startswith("videos_@") and file.endswith(".txt"):
                        video_files.append(file)
            except:
                pass
            
            if not video_files:
                print("❌ No video list files found (videos_@ChannelName.txt)")
                break
            
            print("Found video list files:")
            for i, file in enumerate(video_files, 1):
                print(f"{i}. {file}")
            
            choice = input(f"\nSelect file (1-{len(video_files)}) or 'all' for all files: ").strip().lower()
            
            if choice == "all":
                # Process all files
                for file in video_files:
                    channel_name = file[7:-4]  # Remove 'videos_' and '.txt'
                    print(f"\n{'='*50}")
                    print(f"Processing: {file} -> OriginalCaptions_{channel_name}")
                    print(f"{'='*50}")
                    batch_download_captions(file, channel_name)
            else:
                # Process single file
                try:
                    file_index = int(choice) - 1
                    if 0 <= file_index < len(video_files):
                        file = video_files[file_index]
                        channel_name = file[7:-4]  # Remove 'videos_' and '.txt'
                        batch_download_captions(file, channel_name)
                    else:
                        print("❌ Invalid file number.")
                except ValueError:
                    print("❌ Please enter a valid number or 'all'.")
            break
            
        elif choice == "3":
            print("👋 Goodbye!")
            break
            
        else:
            print("❌ Invalid choice. Please enter 1, 2, or 3.")
