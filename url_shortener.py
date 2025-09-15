#!/usr/bin/env python3
"""
URL Shortener Script for WhatsApp Catalog Automation
Bulk shortens all URLs in the CSV file using TinyURL API
"""

import pandas as pd
import requests
import time
import logging
from pathlib import Path
import sys
from typing import List, Optional

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("url_shortener.log", encoding="utf-8"),
    ],
)

# TinyURL API configuration
TINYURL_API_KEY = "ihsYdzvDPbbgW02wOhttRxZVaBmitRxs0aa0tGBoTkMcozCgCALsIKvNwwzU"
TINYURL_API_URL = "https://api.tinyurl.com/create"

class URLShortener:
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        self.shortened_count = 0
        self.failed_count = 0
    
    def shorten_url(self, long_url: str, alias: Optional[str] = None) -> Optional[str]:
        """Shorten a single URL using TinyURL API"""
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            data = {
                "url": long_url,
                "domain": "tinyurl.com"
            }
            
            # Add custom alias if provided (optional)
            if alias:
                data["alias"] = alias
            
            response = self.session.post(TINYURL_API_URL, json=data, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                short_url = result.get("data", {}).get("tiny_url")
                if short_url:
                    self.shortened_count += 1
                    logging.info(f"[SUCCESS] Shortened: {long_url[:50]}... -> {short_url}")
                    return short_url
                else:
                    logging.error(f"[ERROR] No short URL in response: {result}")
                    self.failed_count += 1
                    return None
            else:
                logging.error(f"[ERROR] API error {response.status_code}: {response.text}")
                self.failed_count += 1
                return None
                
        except Exception as e:
            logging.error(f"[ERROR] Failed to shorten {long_url[:50]}...: {e}")
            self.failed_count += 1
            return None
    
    def process_csv_file(self, csv_path: str, output_path: Optional[str] = None) -> bool:
        """Process CSV file and shorten all URLs"""
        try:
            # Read CSV file
            logging.info(f"[INFO] Reading CSV file: {csv_path}")
            df = pd.read_csv(csv_path, encoding="utf-8-sig")
            
            # Find URL column
            url_column = None
            for col in df.columns:
                col_lower = col.lower().strip()
                if 'url' in col_lower and col_lower != 'image_url':
                    url_column = col
                    break
            
            if not url_column:
                logging.error("[ERROR] No URL column found in CSV file")
                return False
            
            logging.info(f"[INFO] Found URL column: '{url_column}'")
            logging.info(f"[INFO] Total rows to process: {len(df)}")
            
            # Create new column for shortened URLs
            short_url_column = f"{url_column}_short"
            df[short_url_column] = ""
            
            # Process each URL
            for index, row in df.iterrows():
                original_url = str(row[url_column]).strip()
                
                if not original_url or original_url == 'nan' or not original_url.startswith('http'):
                    logging.warning(f"[SKIP] Row {index + 1}: Invalid URL '{original_url}'")
                    continue
                
                logging.info(f"[INFO] Processing row {index + 1}/{len(df)}: {original_url[:50]}...")
                
                # Create a meaningful alias from product name if available
                alias = None
                if 'title' in df.columns:
                    title = str(row['title']).strip()[:20]  # First 20 chars of title
                    alias = title.lower().replace(' ', '-').replace('_', '-')
                    # Remove special characters for valid alias
                    import re
                    alias = re.sub(r'[^a-z0-9-]', '', alias)
                    if len(alias) < 3:
                        alias = None
                
                # Shorten the URL
                short_url = self.shorten_url(original_url, alias)
                
                if short_url:
                    df.at[index, short_url_column] = short_url
                    logging.info(f"[SUCCESS] Row {index + 1}: {short_url}")
                else:
                    df.at[index, short_url_column] = original_url  # Keep original if shortening fails
                    logging.warning(f"[WARN] Row {index + 1}: Using original URL due to shortening failure")
                
                # Rate limiting - be nice to the API
                time.sleep(1)  # 1 second between requests
            
            # Save the updated CSV
            if not output_path:
                # Create output filename
                input_path = Path(csv_path)
                output_path = input_path.parent / f"{input_path.stem}_with_short_urls{input_path.suffix}"
            
            df.to_csv(output_path, index=False, encoding="utf-8-sig")
            
            # Summary
            logging.info(f"[SUMMARY] Processing complete!")
            logging.info(f"[SUMMARY] Total URLs processed: {len(df)}")
            logging.info(f"[SUMMARY] Successfully shortened: {self.shortened_count}")
            logging.info(f"[SUMMARY] Failed to shorten: {self.failed_count}")
            logging.info(f"[SUMMARY] Output saved to: {output_path}")
            
            return True
            
        except Exception as e:
            logging.error(f"[ERROR] Failed to process CSV file: {e}")
            return False

def main():
    """Main function"""
    if len(sys.argv) < 2:
        print("Usage: python url_shortener.py <csv_file_path> [output_file_path]")
        print("Example: python url_shortener.py products.csv products_shortened.csv")
        sys.exit(1)
    
    csv_path = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else None
    
    if not Path(csv_path).exists():
        print(f"Error: CSV file not found: {csv_path}")
        sys.exit(1)
    
    logging.info("[INFO] Starting URL Shortener Script")
    logging.info(f"[INFO] Input file: {csv_path}")
    logging.info(f"[INFO] Output file: {output_path if output_path else 'Auto-generated'}")
    
    # Create shortener instance
    shortener = URLShortener(TINYURL_API_KEY)
    
    # Process the file
    success = shortener.process_csv_file(csv_path, output_path)
    
    if success:
        logging.info("[SUCCESS] URL shortening completed successfully!")
        sys.exit(0)
    else:
        logging.error("[ERROR] URL shortening failed!")
        sys.exit(1)

if __name__ == "__main__":
    main()