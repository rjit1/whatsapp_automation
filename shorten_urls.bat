@echo off
echo ===================================
echo WhatsApp Catalog URL Shortener
echo ===================================
echo.

REM Check if CSV file path is provided
if "%1"=="" (
    echo Usage: shorten_urls.bat ^<csv_file^>
    echo Example: shorten_urls.bat "gurtoys_products.csv"
    echo.
    pause
    exit /b 1
)

REM Check if CSV file exists
if not exist "%1" (
    echo Error: CSV file not found: %1
    echo.
    pause
    exit /b 1
)

echo Input CSV file: %1
echo.
echo Starting URL shortening process...
echo This may take a few minutes depending on the number of URLs...
echo.

REM Run the Python script
python url_shortener.py "%1"

echo.
echo ===================================
echo URL Shortening Complete!
echo ===================================
echo.
echo The output file with shortened URLs has been created.
echo You can now run the WhatsApp automation with the new file.
echo.
pause