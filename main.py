#!/usr/bin/env python3
"""
Main YouTube Manager Script
This script provides functionalities to:
1. Get all video URLs from YouTube channels
2. Download captions for individual videos
3. Batch download captions from list files
4. Generate rewritten scripts from downloaded captions (OpenAI)
"""

import yt_dlp
import os
import re
from getvideos import get_captions_to_file, extract_video_id
from script_generator import generate_for_channels_root


def get_existing_videos_info(file_path):
    """
    Parse existing video list file to get the most recent upload date.
    
    Args:
        file_path (str): Path to existing video list file
    
    Returns:
        tuple: (most_recent_date, existing_video_ids)
    """
    if not os.path.exists(file_path):
        return None, set()
    
    existing_ids = set()
    most_recent_date = None
    
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                
                # Parse format: DATE | TITLE | URL
                if " | " in line:
                    parts = line.split(" | ")
                    if len(parts) >= 3:
                        date_str = parts[0]
                        url = parts[2]
                        
                        # Extract video ID from URL
                        if "watch?v=" in url:
                            vid_id = url.split("watch?v=")[1].split("&")[0]
                            existing_ids.add(vid_id)
                        
                        # Track most recent date
                        if not most_recent_date or date_str > most_recent_date:
                            most_recent_date = date_str
                else:
                    # Old format - just URL
                    if "watch?v=" in line:
                        vid_id = line.split("watch?v=")[1].split("&")[0]
                        existing_ids.add(vid_id)
    except Exception as e:
        print(f"Warning: Error reading existing file {file_path}: {e}")
    
    return most_recent_date, existing_ids


def get_all_videos(channel_url, out_file="channel_videos.txt"):
    """
    Extract all video URLs from a YouTube channel and save to file with dates.
    
    Args:
        channel_url (str): YouTube channel URL
        out_file (str): Output filename for the video list
    
    Returns:
        list: List of video URLs
    """
    # Check for existing videos to avoid duplicates and resume from recent date
    most_recent_date, existing_ids = get_existing_videos_info(out_file)
    
    if most_recent_date:
        print(f"📅 Found existing video list. Most recent video: {most_recent_date}")
        # Auto-resume without user prompt
        print("↩️  Auto-resuming from most recent date and existing IDs...")
    
    # Ensure we're getting the videos tab specifically
    if not channel_url.endswith('/videos'):
        if channel_url.endswith('/'):
            channel_url = channel_url + 'videos'
        else:
            channel_url = channel_url + '/videos'
    
    ydl_opts = {
        # Keep yt-dlp quiet; we'll print our own messages
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        # Use flat extraction to avoid per-item fetching/noisy logs
        "extract_flat": True,
        "skip_download": True,
        "playlistend": None,
        "ignoreerrors": True,
        "writeinfojson": False,
        "format": "worst",
    }

    print(f"Fetching from URL: {channel_url}")
    
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(channel_url, download=False)
        except Exception as e:
            print(f"Error extracting channel info: {e}")
            return []
        
        entries = info.get("entries", [])
        if not entries:
            print("No videos found, or channel URL invalid.")
            return []

        # Total count from channel vs existing count
        total_count = len(entries)
        existing_count = len(existing_ids)
        print(f"📈 Channel has {total_count} videos; you have {existing_count} recorded.")
        if total_count <= existing_count:
            print("✅ Counts match or you have more. Skipping this channel.")
            return []

        video_data = []
        new_videos = 0
        skipped_old = 0
        
        for e in entries:
            if e is None:
                continue
                
            vid_id = e.get("id")
            title = e.get("title", "No Title")
            upload_date = e.get("upload_date", "Unknown")
            
            # Skip if we already have this video
            if vid_id in existing_ids:
                continue
            
            # Since extract_flat=False, we should have upload_date already
            # But let's also check alternative date fields
            if upload_date == "Unknown" or upload_date is None:
                upload_date = e.get("timestamp")
                if upload_date:
                    # Convert timestamp to date
                    import datetime
                    try:
                        dt = datetime.datetime.fromtimestamp(upload_date)
                        upload_date = dt.strftime("%Y%m%d")
                    except:
                        upload_date = "Unknown"
            
            # Format upload date (YYYYMMDD -> YYYY-MM-DD). Normalize missing to empty string
            if isinstance(upload_date, str) and upload_date != "Unknown" and len(upload_date) == 8:
                try:
                    formatted_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:8]}"
                except:
                    formatted_date = ""
            elif isinstance(upload_date, str) and upload_date != "Unknown":
                formatted_date = upload_date
            else:
                formatted_date = ""
            
            # Skip videos older than our most recent date if resuming
            if most_recent_date and formatted_date and formatted_date < most_recent_date:
                skipped_old += 1
                continue
            
            # Validate video ID and create URL
            if vid_id and len(vid_id) == 11:  # YouTube video IDs are 11 characters
                url = f"https://www.youtube.com/watch?v={vid_id}"
                
                # Clean title (remove characters that might cause issues)
                clean_title = title.replace(" | ", " - ").replace("\n", " ").replace("\r", " ")
                
                video_data.append({
                    'date': formatted_date or "",
                    'title': clean_title,
                    'url': url,
                    'id': vid_id
                })
                new_videos += 1

        print(f"Processed {len(entries)} entries, found {new_videos} new videos")
        if skipped_old > 0:
            print(f"Skipped {skipped_old} videos older than {most_recent_date}")

        # Sort by date (newest first); safe when some dates are missing
        video_data.sort(key=lambda x: x.get('date') or "", reverse=True)
        
        # Read existing content (if any), to append below the new section
        existing_content = []
        if os.path.exists(out_file):
            try:
                with open(out_file, "r", encoding="utf-8") as f:
                    existing_content = [ln for ln in f.readlines()]
            except Exception as e:
                print(f"Warning: Could not read existing file: {e}")

        # Write to file (append new videos at the top)
        with open(out_file, "w", encoding="utf-8") as f:
            # Write new videos first
            for video in video_data:
                f.write(f"{video['date']} | {video['title']} | {video['url']}\n")

            # Append previous content under a marker
            if existing_content:
                f.write("\n# --- Previously downloaded videos ---\n")
                for line in existing_content:
                    if line.strip() and not line.startswith("# --- Previously downloaded videos ---"):
                        f.write(line)

        # Return just the URLs for compatibility
        urls = [video['url'] for video in video_data]
        return urls


def download_captions_mode():
    """Handle single video caption downloading."""
    print("\n🎬 Single Video Caption Downloader")
    print("-" * 40)
    
    # Prompt user for YouTube URL
    video_url = input("Enter YouTube video URL: ").strip()
    
    if not video_url:
        print("❌ No URL provided.")
        return False
    
    # Extract video ID and check if captions already exist
    video_id = extract_video_id(video_url)
    caption_filename = f"captions_{video_id}.txt"
    
    if os.path.exists(caption_filename):
        print(f"\n📄 Captions already exist: {os.path.abspath(caption_filename)}")
        overwrite = input("Do you want to download again? (y/N): ").strip().lower()
        if overwrite not in ['y', 'yes']:
            print("✅ Using existing captions file.")
            return True
    
    print(f"\n🔄 Processing video: {video_url}")
    print("Please wait...")
    
    # Call the caption download function from getvideos.py
    success, message = get_captions_to_file(video_url)
    
    if success:
        print(f"\n✅ Captions saved to {message}")
        return True
    else:
        print(f"\n❌ {message}")
        return False


def channel_list_mode():
    """Handle channel video listing."""
    print("\n📺 Channel Video List Generator")
    print("-" * 40)
    
    mode = input("Choose mode:\n1. Single channel\n2. Multiple predefined channels\nEnter choice (1/2): ").strip()
    
    if mode == "1":
        # Single channel mode
        channel_url = input("Enter YouTube channel URL: ").strip()
        if not channel_url:
            print("❌ No channel URL provided.")
            return False
        
        channel_name = channel_url.split('/')[-1]
        out_file = f"videos_{channel_name}.txt"
        
        print(f"\n🔄 Fetching videos for channel: {channel_url}")
        print("Please wait...")
        
        try:
            videos = get_all_videos(channel_url, out_file)
            if videos:
                print(f"\n✅ Found {len(videos)} videos")
                print(f"📄 Video list saved to: {os.path.abspath(out_file)}")
                return True
            else:
                print("❌ No videos found or invalid channel URL.")
                return False
        except Exception as e:
            print(f"❌ Error: {e}")
            return False
    
    elif mode == "2":
        # Multiple predefined channels mode
        channels = [
            "https://www.youtube.com/@TheGrowthParadoxYT",
            "https://www.youtube.com/@DailyJesusDevotional"
        ]
        
        print(f"\n🔄 Processing {len(channels)} predefined channels...")
        
        total_videos = 0
        for ch in channels:
            print(f"\nFetching videos for channel: {ch}")
            channel_name = ch.split('/')[-1]
            out_file = f"videos_{channel_name}.txt"
            
            try:
                vids = get_all_videos(ch, out_file)
                print(f"✅ Found {len(vids)} videos for {ch}")
                print(f"📄 Saved to: {out_file}")
                total_videos += len(vids)
            except Exception as e:
                print(f"❌ Error processing {ch}: {e}")
        
        print(f"\n🎉 Total videos found across all channels: {total_videos}")
        return True
    
    else:
        print("❌ Invalid choice. Please enter 1 or 2.")
        return False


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
    processed_videos = set()
    try:
        for filename in os.listdir(caption_folder):
            if filename.startswith("captions_") and filename.endswith(".txt"):
                vid_id = filename[9:-4]  # Remove 'captions_' and '.txt'
                processed_videos.add(vid_id)
    except:
        pass
    
    # Read video list
    video_urls = []
    try:
        with open(video_list_file, "r", encoding="utf-8") as f:
            for raw_line in f:
                # Preserve leading spaces (they carry meaning for empty-date lines)
                line = raw_line.rstrip("\r\n")

                # Stop reading when we hit the historical section marker (tolerate leading spaces)
                if line.lstrip().startswith("# --- Previously downloaded videos ---"):
                    break

                # Skip empty or comment lines
                if not line.strip() or line.lstrip().startswith("#"):
                    continue

                # Extract URL robustly (works with or without date/title columns)
                m = re.search(r"https?://www\.youtube\.com/watch\?v=[\w-]{11}", line)
                if m:
                    video_urls.append(m.group(0))
                    continue

                # Fallback: split columns if present
                if " | " in line:
                    parts = line.split(" | ")
                    if len(parts) >= 2 and "youtube.com/watch" in parts[-1]:
                        video_urls.append(parts[-1].strip())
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
        
        # Add delay between requests to avoid rate limiting (except for first video)
        if i > 1:
            import time
            print(f"   ⏱️ Waiting 5 seconds to avoid rate limiting...")
            time.sleep(5)
        
        try:
            # Add more detailed debugging
            print(f"   🔍 Extracting video info...")
            success, message = get_captions_to_file(url)
            
            if success:
                # Move the file to our folder
                original_file = f"captions_{vid_id}.txt"
                if os.path.exists(original_file):
                    import shutil
                    shutil.move(original_file, caption_file)
                    print(f"✅ Saved: {caption_file}")
                    successful += 1
                else:
                    print(f"⚠️ Caption file not found: {original_file}")
                    failed += 1
            else:
                # Print detailed diagnostics from caption fetcher
                if "yt-dlp failed" in message:
                    print(f"❌ Video extraction failed: {message}")
                else:
                    print(f"❌ Caption fetch failed: {message}")
                failed += 1
                
        except Exception as e:
            print(f"❌ Unexpected error: {str(e)}")
            failed += 1
    
    print(f"\n🎉 Caption Download Complete!")
    print(f"✅ Successful: {successful}")
    print(f"❌ Failed: {failed}")
    print(f"📁 Captions saved in: {os.path.abspath(caption_folder)}")
    
    return True


def main():
    """Main function with menu system."""
    print("🚀 YouTube Manager")
    print("=" * 30)
    print("Choose an option:")
    print("1. Download captions for a single video")
    print("2. Get list of all videos from channel(s)")
    print("3. Batch download captions from txt files")
    print("4. Generate rewritten scripts from OriginalCaptions_* (OpenAI)")
    print("5. Exit")
    print("-" * 30)
    
    while True:
        choice = input("\nEnter your choice (1/2/3/4/5): ").strip()
        
        if choice == "1":
            download_captions_mode()
            break
        elif choice == "2":
            channel_list_mode()
            break
        elif choice == "3":
            # Batch download captions from existing txt files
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
        elif choice == "4":
            # Generate rewritten scripts for all channels with downloaded captions
            print("\n📝 Script Generation (OpenAI)")
            print("-" * 40)
            print("This will scan folders named like OriginalCaptions_@Channel and write to RewrittenScripts_@Channel.")
            print("Make sure your OPENAI_API_KEY is set in your environment.")
            try:
                generate_for_channels_root(".")
            except Exception as e:
                print(f"❌ Error: {e}")
            break
        elif choice == "5":
            print("👋 Goodbye!")
            break
        else:
            print("❌ Invalid choice. Please enter 1, 2, 3, 4, or 5.")


if __name__ == "__main__":
    main()
