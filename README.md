# YouTube Transcript Scraper

A Python script that scrapes YouTube transcripts from channels without using the official YouTube API.

## Features

- Scrapes transcripts from YouTube channels
- Avoids duplicate transcription by tracking already processed videos
- Saves transcripts to local files
- Works with both manual and automatic captions
- No official YouTube API required

## Setup

1. Activate the virtual environment:
   ```bash
   # On Windows
   venv\Scripts\activate
   
   # On macOS/Linux
   source venv/bin/activate
   ```

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

## Usage

Run the script:
```bash
python youtube_transcript_scraper.py
```

## Files Created

- `transcripts/` - Folder containing all scraped transcripts
- `transcribed_videos.json` - Record of already transcribed videos
- `youtube_transcript_scraper.py` - Main script

## How it Works

1. The script extracts video information from YouTube channels using `yt-dlp`
2. For each video, it attempts to download English subtitles/captions
3. Transcripts are saved as text files in the `transcripts/` folder
4. Video IDs are tracked in `transcribed_videos.json` to avoid duplicates
5. The script processes the latest 5 videos from each channel

## Dependencies

- `yt-dlp` - For extracting YouTube video information and subtitles
- `requests` - For downloading subtitle files
- `beautifulsoup4` - For parsing subtitle XML content
- `lxml` - XML parser for BeautifulSoup

## Notes

- The script includes rate limiting to avoid being blocked
- It prioritizes manual subtitles over automatic captions
- Only English subtitles are downloaded
- Videos without available subtitles are skipped
