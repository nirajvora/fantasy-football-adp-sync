# Fantasy Football ADP Sync with Yahoo Integration

A comprehensive Fantasy Football Average Draft Position (ADP) tracker that scrapes live ADP data from multiple sources and integrates with Yahoo Fantasy leagues to track drafted players in real-time during your draft.

## What This Project Does

This application provides a web-based interface for tracking fantasy football ADP data with the following key features:

### Core Functionality
- **Live ADP Data**: Scrapes current ADP data from FantasyFootballCalculator.com and FantasyPros
- **Multiple Formats**: Supports Half-PPR, 2QB, and hybrid formats
- **Yahoo Integration**: Connects to your Yahoo Fantasy league to automatically track drafted players
- **Real-time Updates**: Automatically syncs with your Yahoo draft to mark players as drafted/available
- **Web Interface**: Clean, responsive web UI for easy draft-day usage

### Data Sources
1. **Half-PPR ADP**: Standard half-point PPR rankings from FantasyFootballCalculator.com
2. **2QB ADP**: Superflex/2QB rankings from FantasyFootballCalculator.com  
3. **Hybrid Format**: Combines Half-PPR non-QB players with 2QB quarterback rankings
4. **FantasyPros 2QB + Half-PPR**: Native 2QB + Half-PPR data from FantasyPros

### Yahoo Fantasy Integration
- Automatically connects to your Yahoo Fantasy league
- Tracks all drafted players in real-time
- Updates ADP tables to show drafted vs. available players
- Supports manual sync and automatic refresh

## Prerequisites

- Python 3.11 or higher
- A Yahoo Developer App (for Yahoo Fantasy integration)
- Internet connection for scraping ADP data

## Setup Instructions

### 1. Clone and Navigate to Project

```bash
git clone <repository-url>
cd fantasy_football_adp_sync
```

### 2. Create Virtual Environment (Recommended)

```bash
# Create virtual environment
python -m venv venv

# Activate virtual environment
# On macOS/Linux:
source venv/bin/activate
# On Windows:
venv\Scripts\activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Set Up Yahoo Developer App

**This step is crucial for Yahoo Fantasy integration to work.**

1. Go to [Yahoo Developer Apps](https://developer.yahoo.com/apps/create/)
2. Click "Create an App"
3. Fill out the application form:
   - **Application Name**: Choose any name (e.g., "Fantasy Football ADP Tracker")
   - **Application Type**: Select "Web Application"
   - **Description**: Brief description of your app
   - **Home Page URL**: You can use `http://localhost:8000` or any URL
   - **Redirect URI(s)**: **IMPORTANT** - Use `oob` (out-of-band) or `https://localhost:8080`
   - **API Permissions**: Select "Fantasy Sports" and check "Read"

4. After creating the app, you'll receive:
   - **Client ID** (Consumer Key)
   - **Client Secret** (Consumer Secret)

### 5. Create Environment File

Create a `.env` file in the root directory of the project with your Yahoo app credentials:

```bash
# Create .env file
touch .env
```

Add the following content to your `.env` file:

```env
# Yahoo Developer App Credentials
# Get these from https://developer.yahoo.com/apps/create/
CLIENT_ID=your_client_id_here
CLIENT_SECRET=your_client_secret_here

# Optional: Specific App ID if needed
APP_ID=your_app_id_here
```

**Replace the placeholder values with your actual credentials from the Yahoo Developer App you created.**

### 6. Configure Yahoo League (Optional)

If you want to connect to a specific Yahoo league, you can modify the league configuration in `main.py`:

```python
"yahoo_config": {
    "sport": "nfl",
    "league_id": "your_league_id_here",  # Optional - will auto-detect if empty
    "year": 2025  # Adjust for current season
}
```

**Note**: If you don't specify a league_id, the app will automatically use the first available league in your Yahoo account.

## Running the Application

### Start the Server

```bash
python main.py
```

The server will start on `http://localhost:8000`

### First-Time Yahoo Authentication

When you first run the application:

1. The server will start and attempt to connect to Yahoo
2. If this is your first time, it will open a browser window for Yahoo authentication
3. Log in to your Yahoo account and authorize the application
4. The app will create an `oauth2.json` file to store your authentication tokens
5. Future runs will use the stored tokens automatically

### Access the Web Interface

Open your browser and navigate to:
```
http://localhost:8000
```

## Using the Application

### Web Interface Features

1. **Yahoo Status**: Shows connection status and number of drafted players
2. **Three Data Tabs**:
   - **Hybrid**: Half-PPR players + 2QB quarterbacks (recommended for superflex leagues)
   - **Half-PPR**: Standard half-point PPR rankings
   - **Native 2QB + Half PPR**: FantasyPros 2QB + Half-PPR data

3. **Controls**:
   - **Refresh ADP Data**: Updates rankings from external sources
   - **Sync Yahoo Draft**: Pulls latest drafted players from your Yahoo league
   - **Hide Drafted Players**: Toggle to hide/show already drafted players

### API Endpoints

The application also provides REST API endpoints:

- `GET /api/data/{format}` - Get ADP data (hybrid, halfppr, fphalfppr)
- `GET /api/yahoo/status` - Check Yahoo connection status
- `POST /api/yahoo/sync` - Manually sync Yahoo draft data
- `POST /api/refresh` - Refresh ADP data from sources
- `GET /api/status` - Get overall application status

## Troubleshooting

### Yahoo Authentication Issues

1. **"Missing CLIENT_ID/CLIENT_SECRET"**:
   - Verify your `.env` file exists and contains the correct credentials
   - Make sure there are no extra spaces or quotes around the values

2. **"Authentication failed"**:
   - Check that your Yahoo Developer App is configured correctly
   - Ensure the redirect URI is set to `oob` or `https://localhost:8080`
   - Try deleting `oauth2.json` and re-authenticating

3. **"No leagues found"**:
   - Make sure you're in at least one Yahoo Fantasy Football league for the specified year
   - Check that the year in the configuration matches your league's year

### Data Scraping Issues

1. **"Could not find table"**:
   - The external websites may have changed their structure
   - Check your internet connection
   - The sites may be temporarily unavailable

2. **Empty data returned**:
   - Verify the URLs in `adp_sync.py` are still valid
   - Check if the websites have anti-bot measures in place

### General Issues

1. **Port already in use**:
   ```bash
   # Run on a different port
   uvicorn main:app --host 0.0.0.0 --port 8001
   ```

2. **Module not found errors**:
   ```bash
   # Make sure you're in the virtual environment and dependencies are installed
   pip install -r requirements.txt
   ```

## Development

### Project Structure

```
fantasy_football_adp_sync/
├── main.py                 # FastAPI server and web interface
├── adp_sync.py            # ADP data scraping logic
├── yahoo.py               # Yahoo Fantasy API integration
├── adp_data_structure.py  # Data structure for player management
├── requirements.txt       # Python dependencies
├── .env                   # Environment variables (create this)
├── .gitignore            # Git ignore file
└── README.md             # This file
```

### Key Components

- **FastAPI Server**: Serves web interface and API endpoints
- **ADP Scraper**: Scrapes live data from FantasyFootballCalculator.com and FantasyPros
- **Yahoo Integration**: Connects to Yahoo Fantasy API for draft tracking
- **Data Management**: Efficient data structures for player ranking and draft status

## Contributing

Feel free to submit issues and enhancement requests!

## License

This project is for personal use. Please respect the terms of service of the data sources (FantasyFootballCalculator.com, FantasyPros, Yahoo Fantasy).
