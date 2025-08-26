#!/usr/bin/env python3
"""
FastAPI server for Fantasy Football ADP data with Yahoo Fantasy integration
Serves live ADP data with Yahoo draft sync and lightweight UI
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from typing import List, Dict, Any, Optional
import asyncio
from contextlib import asynccontextmanager
import time
import logging
from datetime import datetime, timedelta

from adp_sync import scrape_adp_data, url_bank
from adp_data_structure import OrderedPlayerData, create_ordered_data_from_scraped
from yahoo import YahooFantasyDraftTracker, create_oauth_file

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global data storage
app_data = {
    # Existing ADP data
    "hybrid_data": None,
    "half_ppr_data": None,
    "fp_half_ppr_data": None,
    "last_updated": None,
    
    # Yahoo integration state
    "yahoo_tracker": None,
    "yahoo_authenticated": False,
    "yahoo_drafted_players": [],
    "yahoo_last_sync": None,
    "oauth_tokens": None,
    "yahoo_auth_error": None,
    "yahoo_config": {
        "sport": "nfl",
        "league_id": "461.l.1333609", 
        "year": 2025
    }
}

async def initialize_yahoo_tracker():
    """Initialize Yahoo Fantasy tracker with authentication"""
    try:
        logger.info("Initializing Yahoo Fantasy tracker...")
        
        # Check for OAuth file
        if not create_oauth_file():
            logger.info("No OAuth file found, will need authentication")
        
        # Initialize tracker
        config = app_data["yahoo_config"]
        tracker = YahooFantasyDraftTracker(
            sport=config["sport"],
            league_id=config["league_id"],
            year=config["year"]
        )
        
        # Attempt authentication
        logger.info("Attempting Yahoo authentication...")
        tracker.authenticate()
        
        # Store successful authentication
        app_data["yahoo_tracker"] = tracker
        app_data["yahoo_authenticated"] = True
        app_data["yahoo_auth_error"] = None
        logger.info("Yahoo authentication successful")
        
        return True
        
    except Exception as e:
        logger.error(f"Yahoo initialization failed: {e}")
        app_data["yahoo_tracker"] = None
        app_data["yahoo_authenticated"] = False
        app_data["yahoo_auth_error"] = str(e)
        return False

async def sync_yahoo_data():
    """Sync drafted players from Yahoo Fantasy and update ADP data accordingly"""
    if not app_data["yahoo_authenticated"] or not app_data["yahoo_tracker"]:
        logger.warning("Yahoo not authenticated, skipping sync")
        return False
    
    try:
        logger.info("Syncing Yahoo draft data...")
        
        # Get drafted players from Yahoo
        drafted_players = app_data["yahoo_tracker"].get_drafted_player_names()
        
        app_data["yahoo_drafted_players"] = drafted_players
        app_data["yahoo_last_sync"] = time.time()
        
        logger.info(f"Retrieved {len(drafted_players)} drafted players from Yahoo")
        
        # Update draft status in all ADP datasets
        for data_key in ["hybrid_data", "half_ppr_data", "fp_half_ppr_data"]:
            if app_data[data_key] is not None:
                # Reset all players to "Undrafted" first
                app_data[data_key].add_draft_status_to_all()
                
                # Mark drafted players
                for player_name in drafted_players:
                    success = app_data[data_key].update_draft_status(player_name, "Drafted")
                    if not success:
                        logger.debug(f"Player '{player_name}' not found in {data_key}")
        
        logger.info("Yahoo sync completed successfully")
        return True
        
    except Exception as e:
        logger.error(f"Yahoo sync failed: {e}")
        # Don't mark as unauthenticated for sync errors, might be temporary
        return False

async def ensure_yahoo_authenticated():
    """Ensure Yahoo is authenticated, attempt token refresh if needed"""
    if not app_data["yahoo_tracker"]:
        return await initialize_yahoo_tracker()
    
    if app_data["yahoo_authenticated"]:
        try:
            # Test if current authentication is still valid
            # This is a lightweight check - if it fails, we'll try to refresh
            test_call = app_data["yahoo_tracker"].get_drafted_player_names()
            return True
        except Exception as e:
            logger.warning(f"Yahoo authentication test failed: {e}")
            # Try to re-authenticate
            return await initialize_yahoo_tracker()
    
    return False

async def refresh_data():
    """Refresh ADP data from sources (Yahoo sync happens separately on GET calls)"""
    logger.info("Refreshing ADP data...")
    
    try:
        # Scrape data for all formats
        qb2_scraped = scrape_adp_data(url_bank["2qb"], "ffc")
        half_ppr_scraped = scrape_adp_data(url_bank["half_ppr"], "ffc")
        fp_half_ppr_scraped = scrape_adp_data(url_bank["2qb_half_ppr"], "fp")
        
        # Convert to OrderedPlayerData for efficient operations
        qb2_data = create_ordered_data_from_scraped(qb2_scraped)
        half_ppr_data = create_ordered_data_from_scraped(half_ppr_scraped)
        fp_half_ppr_data = create_ordered_data_from_scraped(fp_half_ppr_scraped)
        
        # Create hybrid data: half-PPR without QBs + QBs from 2QB data
        hybrid_data = create_ordered_data_from_scraped(half_ppr_scraped)
        hybrid_data.drop_players_by_position("QB")
        
        # Get QBs from 2QB data and insert them maintaining their relative order
        qb_players = qb2_data.get_by_position("QB")
        
        for qb in qb_players:
            qb2_idx = qb.get('#', 0) - 1 if isinstance(qb.get('#'), int) else 0
            hybrid_data.insert_player(qb, qb2_idx)
        
        # Add draft status to all players (defaults to "Undrafted")
        hybrid_data.add_draft_status_to_all()
        half_ppr_data.add_draft_status_to_all()
        fp_half_ppr_data.add_draft_status_to_all()
        
        # Update global data
        app_data["hybrid_data"] = hybrid_data
        app_data["half_ppr_data"] = half_ppr_data
        app_data["fp_half_ppr_data"] = fp_half_ppr_data
        app_data["last_updated"] = time.time()
        
        logger.info(f"ADP data refreshed successfully. Hybrid: {len(hybrid_data)} players, Half-PPR: {len(half_ppr_data)} players, FP Half-PPR: {len(fp_half_ppr_data)} players")
        
    except Exception as e:
        logger.error(f"Error refreshing ADP data: {e}")
        raise

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Load initial data and attempt Yahoo authentication
    await refresh_data()
    await initialize_yahoo_tracker()
    yield
    # Shutdown: Clean up if needed
    pass

# Create FastAPI app with lifespan
app = FastAPI(
    title="Fantasy Football ADP Tracker with Yahoo Integration",
    description="Live ADP data from FantasyFootballCalculator.com with Yahoo Fantasy draft sync",
    version="2.0.0",
    lifespan=lifespan
)

@app.get("/", response_class=HTMLResponse)
async def get_ui():
    """Serve the main UI with Yahoo integration status"""
    html_content = """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Fantasy Football ADP Tracker with Yahoo</title>
        <style>
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                margin: 0;
                padding: 20px;
                background-color: #f5f5f5;
            }
            .container {
                max-width: 1200px;
                margin: 0 auto;
                background: white;
                border-radius: 8px;
                box-shadow: 0 2px 10px rgba(0,0,0,0.1);
                overflow: hidden;
            }
            .header {
                background: #2c3e50;
                color: white;
                padding: 20px;
                text-align: center;
            }
            .yahoo-status {
                margin: 15px 0;
                padding: 10px;
                border-radius: 4px;
                font-size: 14px;
            }
            .yahoo-connected {
                background: #d4edda;
                border: 1px solid #c3e6cb;
                color: #155724;
            }
            .yahoo-disconnected {
                background: #f8d7da;
                border: 1px solid #f5c6cb;
                color: #721c24;
            }
            .tabs {
                display: flex;
                border-bottom: 1px solid #ddd;
            }
            .tab {
                flex: 1;
                padding: 15px 20px;
                cursor: pointer;
                border: none;
                background: #f8f9fa;
                font-size: 16px;
                transition: background-color 0.2s;
            }
            .tab:hover {
                background: #e9ecef;
            }
            .tab.active {
                background: #007bff;
                color: white;
            }
            .tab-content {
                display: none;
                padding: 20px;
            }
            .tab-content.active {
                display: block;
            }
            .controls {
                display: flex;
                gap: 10px;
                margin-bottom: 20px;
                flex-wrap: wrap;
            }
            .refresh-btn, .yahoo-btn {
                border: none;
                padding: 10px 20px;
                border-radius: 4px;
                cursor: pointer;
                font-size: 14px;
                transition: background-color 0.2s;
            }
            .refresh-btn {
                background: #28a745;
                color: white;
            }
            .refresh-btn:hover {
                background: #218838;
            }
            .yahoo-btn {
                background: #6f42c1;
                color: white;
            }
            .yahoo-btn:hover {
                background: #5a32a3;
            }
            .status {
                margin-bottom: 15px;
                padding: 10px;
                border-radius: 4px;
                background: #d4edda;
                border: 1px solid #c3e6cb;
                color: #155724;
            }
            table {
                width: 100%;
                border-collapse: collapse;
                font-size: 14px;
            }
            th, td {
                padding: 8px 12px;
                text-align: left;
                border-bottom: 1px solid #ddd;
            }
            th {
                background-color: #f8f9fa;
                font-weight: 600;
                position: sticky;
                top: 0;
                z-index: 10;
            }
            tr:nth-child(even) {
                background-color: #f8f9fa;
            }
            tr:hover {
                background-color: #e3f2fd;
            }
            .loading {
                text-align: center;
                padding: 40px;
                color: #666;
            }
            .error {
                background: #f8d7da;
                border: 1px solid #f5c6cb;
                color: #721c24;
            }
            .player-name {
                font-weight: 600;
            }
            .position {
                background: #6c757d;
                color: white;
                padding: 2px 6px;
                border-radius: 3px;
                font-size: 12px;
                font-weight: 500;
            }
            .position.QB { background: #dc3545; }
            .position.RB { background: #28a745; }
            .position.WR { background: #007bff; }
            .position.TE { background: #ffc107; color: #000; }
            .rank-cell {
                font-weight: 600;
                text-align: center;
                background: #e8f4fd;
            }
            .draft-status-cell {
                text-align: center;
                min-width: 120px;
            }
            .draft-status {
                display: inline-block;
                padding: 4px 8px;
                border-radius: 4px;
                font-size: 12px;
                font-weight: 500;
                min-width: 60px;
            }
            .status-drafted {
                background: #dc3545;
                color: white;
                border: 1px solid #dc3545;
            }
            .status-undrafted {
                background: #28a745;
                color: white;
                border: 1px solid #28a745;
            }
            .drafted-player {
                opacity: 0.7;
                background-color: #f8f9fa;
            }
            .drafted-player:hover {
                background-color: #e9ecef;
            }
            .global-controls {
                margin-top: 15px;
                text-align: center;
            }
            .toggle-container {
                display: inline-flex;
                align-items: center;
                gap: 10px;
                cursor: pointer;
                font-size: 16px;
                font-weight: 500;
            }
            .toggle-slider {
                position: relative;
                width: 50px;
                height: 24px;
                background-color: #ccc;
                border-radius: 24px;
                transition: background-color 0.3s;
            }
            .toggle-slider:before {
                content: "";
                position: absolute;
                width: 20px;
                height: 20px;
                border-radius: 50%;
                background-color: white;
                top: 2px;
                left: 2px;
                transition: transform 0.3s;
            }
            #hide-drafted-toggle:checked + .toggle-slider {
                background-color: #007bff;
            }
            #hide-drafted-toggle:checked + .toggle-slider:before {
                transform: translateX(26px);
            }
            #hide-drafted-toggle {
                display: none;
            }
            .hide-drafted .drafted-player {
                display: none !important;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>Fantasy Football ADP Tracker</h1>
                <p>Live ADP data with Yahoo Fantasy integration</p>
                <div id="yahoo-status" class="yahoo-status">Checking Yahoo connection...</div>
                <div class="global-controls">
                    <label class="toggle-container">
                        <input type="checkbox" id="hide-drafted-toggle" onchange="toggleDraftedPlayers()">
                        <span class="toggle-slider"></span>
                        <span class="toggle-label">Hide Drafted Players</span>
                    </label>
                </div>
            </div>
            
            <div class="tabs">
                <button class="tab active" onclick="showTab('hybrid')">Hybrid (Half-PPR + 2QB)</button>
                <button class="tab" onclick="showTab('halfppr')">Half-PPR</button>
                <button class="tab" onclick="showTab('fphalfppr')">Native 2QB + Half PPR</button>
            </div>
            
            <div id="hybrid" class="tab-content active">
                <div class="controls">
                    <button class="refresh-btn" onclick="refreshData('hybrid')">Refresh ADP Data</button>
                    <button class="yahoo-btn" onclick="syncYahooData('hybrid')">Sync Yahoo Draft</button>
                </div>
                <div id="hybrid-status" class="status">Loading...</div>
                <div id="hybrid-table"></div>
            </div>
            
            <div id="halfppr" class="tab-content">
                <div class="controls">
                    <button class="refresh-btn" onclick="refreshData('halfppr')">Refresh ADP Data</button>
                    <button class="yahoo-btn" onclick="syncYahooData('halfppr')">Sync Yahoo Draft</button>
                </div>
                <div id="halfppr-status" class="status">Loading...</div>
                <div id="halfppr-table"></div>
            </div>
            
            <div id="fphalfppr" class="tab-content">
                <div class="controls">
                    <button class="refresh-btn" onclick="refreshData('fphalfppr')">Refresh ADP Data</button>
                    <button class="yahoo-btn" onclick="syncYahooData('fphalfppr')">Sync Yahoo Draft</button>
                </div>
                <div id="fphalfppr-status" class="status">Loading...</div>
                <div id="fphalfppr-table"></div>
            </div>
        </div>

        <script>
            let currentTab = 'hybrid';
            
            function showTab(tabName) {
                // Hide all tab contents
                document.querySelectorAll('.tab-content').forEach(content => {
                    content.classList.remove('active');
                });
                
                // Remove active class from all tabs
                document.querySelectorAll('.tab').forEach(tab => {
                    tab.classList.remove('active');
                });
                
                // Show selected tab content
                document.getElementById(tabName).classList.add('active');
                
                // Add active class to selected tab
                event.target.classList.add('active');
                
                currentTab = tabName;
            }
            
            async function updateYahooStatus() {
                try {
                    const response = await fetch('/api/yahoo/status');
                    const status = await response.json();
                    const statusElement = document.getElementById('yahoo-status');
                    
                    if (status.authenticated) {
                        statusElement.textContent = `Yahoo Connected: ${status.drafted_count} players drafted`;
                        statusElement.className = 'yahoo-status yahoo-connected';
                        if (status.last_sync) {
                            const lastSync = new Date(status.last_sync * 1000).toLocaleTimeString();
                            statusElement.textContent += ` (Last sync: ${lastSync})`;
                        }
                    } else {
                        statusElement.textContent = `Yahoo Disconnected: ${status.error || 'Not authenticated'}`;
                        statusElement.className = 'yahoo-status yahoo-disconnected';
                    }
                } catch (error) {
                    console.error('Error checking Yahoo status:', error);
                    const statusElement = document.getElementById('yahoo-status');
                    statusElement.textContent = 'Yahoo Status Unknown';
                    statusElement.className = 'yahoo-status yahoo-disconnected';
                }
            }
            
            function createTable(data, containerId, dataType) {
                if (!data || data.length === 0) {
                    document.getElementById(containerId).innerHTML = '<p>No data available</p>';
                    return;
                }
                
                // Get original headers and filter out Draft_Status if it exists, then add it at the end
                const originalHeaders = Object.keys(data[0]).filter(k => k !== 'Draft_Status');
                const headers = ['Absolute_Rank', ...originalHeaders.filter(k => k !== 'Absolute_Rank'), 'Draft_Status'];
                
                let html = '<table><thead><tr>';
                
                headers.forEach(header => {
                    let displayHeader = header.replace('_', ' ');
                    if (header === 'Absolute_Rank') {
                        displayHeader = 'Rank';
                    }
                    html += `<th>${displayHeader}</th>`;
                });
                html += '</tr></thead><tbody>';
                
                data.forEach((player, index) => {
                    const isDrafted = player.Draft_Status === 'Drafted';
                    const rowClass = isDrafted ? 'drafted-player' : '';
                    
                    html += `<tr class="${rowClass}">`;
                    headers.forEach(header => {
                        let value = player[header];
                        
                        if (header === 'Absolute_Rank') {
                            value = player.Absolute_Rank || (index + 1);
                            html += `<td class="rank-cell">${value}</td>`;
                        } else if (header === 'Name') {
                            html += `<td class="player-name">${value}</td>`;
                        } else if (header === 'Pos') {
                            html += `<td><span class="position ${value}">${value}</span></td>`;
                        } else if (header === 'Draft_Status') {
                            const statusClass = value === 'Drafted' ? 'status-drafted' : 'status-undrafted';
                            const statusText = value === 'Drafted' ? 'DRAFTED' : 'AVAILABLE';
                            html += `<td class="draft-status-cell">
                                <span class="draft-status ${statusClass}">${statusText}</span>
                            </td>`;
                        } else {
                            html += `<td>${value}</td>`;
                        }
                    });
                    html += '</tr>';
                });
                
                html += '</tbody></table>';
                document.getElementById(containerId).innerHTML = html;
            }
            
            async function loadData(dataType) {
                const statusId = `${dataType}-status`;
                const tableId = `${dataType}-table`;
                
                try {
                    document.getElementById(statusId).textContent = 'Loading...';
                    document.getElementById(statusId).className = 'status';
                    
                    const response = await fetch(`/api/data/${dataType}`);
                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }
                    
                    const result = await response.json();
                    createTable(result.data, tableId, dataType);
                    
                    const lastUpdated = new Date(result.last_updated * 1000).toLocaleString();
                    let statusText = `ADP updated: ${lastUpdated} | ${result.count} players`;
                    
                    if (result.yahoo_sync_time) {
                        const yahooSync = new Date(result.yahoo_sync_time * 1000).toLocaleString();
                        statusText += ` | Yahoo sync: ${yahooSync}`;
                    }
                    
                    document.getElementById(statusId).textContent = statusText;
                    
                } catch (error) {
                    console.error('Error loading data:', error);
                    document.getElementById(statusId).textContent = `Error: ${error.message}`;
                    document.getElementById(statusId).className = 'status error';
                    document.getElementById(tableId).innerHTML = '<p>Failed to load data</p>';
                }
            }
            
            async function refreshData(dataType) {
                const statusId = `${dataType}-status`;
                
                try {
                    document.getElementById(statusId).textContent = 'Refreshing ADP data...';
                    document.getElementById(statusId).className = 'status';
                    
                    const response = await fetch('/api/refresh', { method: 'POST' });
                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }
                    
                    // Reload the current tab data
                    await loadData(dataType);
                    
                } catch (error) {
                    console.error('Error refreshing data:', error);
                    document.getElementById(statusId).textContent = `Refresh failed: ${error.message}`;
                    document.getElementById(statusId).className = 'status error';
                }
            }
            
            async function syncYahooData(dataType) {
                const statusId = `${dataType}-status`;
                
                try {
                    document.getElementById(statusId).textContent = 'Syncing Yahoo draft data...';
                    document.getElementById(statusId).className = 'status';
                    
                    const response = await fetch('/api/yahoo/sync', { method: 'POST' });
                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }
                    
                    // Update Yahoo status and reload data
                    await updateYahooStatus();
                    await loadData(dataType);
                    
                } catch (error) {
                    console.error('Error syncing Yahoo data:', error);
                    document.getElementById(statusId).textContent = `Yahoo sync failed: ${error.message}`;
                    document.getElementById(statusId).className = 'status error';
                }
            }
            
            function toggleDraftedPlayers() {
                const toggle = document.getElementById('hide-drafted-toggle');
                const container = document.querySelector('.container');
                
                if (toggle.checked) {
                    container.classList.add('hide-drafted');
                } else {
                    container.classList.remove('hide-drafted');
                }
            }
            
            // Load initial data
            document.addEventListener('DOMContentLoaded', function() {
                updateYahooStatus();
                loadData('hybrid');
                loadData('halfppr');
                loadData('fphalfppr');
                
                // Auto-refresh Yahoo status every 30 seconds
                setInterval(() => {
                    updateYahooStatus();
                }, 30 * 1000);
            });
        </script>
    </body>
    </html>
    """
    return html_content

@app.get("/api/data/{data_type}")
async def get_data(data_type: str):
    """Get ADP data for specified type with auto Yahoo sync"""
    if data_type not in ["hybrid", "halfppr", "fphalfppr"]:
        raise HTTPException(status_code=400, detail="Invalid data type. Use 'hybrid', 'halfppr', or 'fphalfppr'")
    
    # Auto-sync Yahoo data on every GET request
    yahoo_synced = False
    if await ensure_yahoo_authenticated():
        yahoo_synced = await sync_yahoo_data()
    
    # Map data type to data key
    data_key_mapping = {
        "hybrid": "hybrid_data",
        "halfppr": "half_ppr_data", 
        "fphalfppr": "fp_half_ppr_data"
    }
    
    data_key = data_key_mapping[data_type]
    
    if app_data[data_key] is None:
        raise HTTPException(status_code=503, detail="Data not available. Try refreshing.")
    
    ordered_list = app_data[data_key].get_ordered_list()
    
    # Add absolute ranking to each player (1-based index)
    for i, player in enumerate(ordered_list):
        player["Absolute_Rank"] = i + 1
    
    response_data = {
        "data": ordered_list,
        "count": len(ordered_list),
        "last_updated": app_data["last_updated"],
        "yahoo_authenticated": app_data["yahoo_authenticated"],
        "yahoo_synced": yahoo_synced
    }
    
    # Add Yahoo sync time if available
    if app_data["yahoo_last_sync"]:
        response_data["yahoo_sync_time"] = app_data["yahoo_last_sync"]
    
    return response_data

@app.post("/api/draft/{data_type}/{player_name}")
async def update_draft_status(data_type: str, player_name: str, status: str = "Drafted"):
    """Update draft status for a specific player"""
    if data_type not in ["hybrid", "halfppr", "fphalfppr"]:
        raise HTTPException(status_code=400, detail="Invalid data type. Use 'hybrid', 'halfppr', or 'fphalfppr'")
    
    # Map data type to data key
    data_key_mapping = {
        "hybrid": "hybrid_data",
        "halfppr": "half_ppr_data", 
        "fphalfppr": "fp_half_ppr_data"
    }
    
    data_key = data_key_mapping[data_type]
    
    if app_data[data_key] is None:
        raise HTTPException(status_code=503, detail="Data not available. Try refreshing.")
    
    success = app_data[data_key].update_draft_status(player_name, status)
    
    if not success:
        raise HTTPException(status_code=404, detail=f"Player '{player_name}' not found")
    
    return {
        "status": "success",
        "message": f"Updated {player_name} draft status to {status}",
        "player": player_name,
        "draft_status": status
    }

@app.post("/api/refresh")
async def refresh_data_endpoint():
    """Manually refresh ADP data (does not sync Yahoo)"""
    try:
        await refresh_data()
        return {
            "status": "success",
            "message": "ADP data refreshed successfully",
            "last_updated": app_data["last_updated"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to refresh ADP data: {str(e)}")

@app.get("/api/yahoo/status")
async def get_yahoo_status():
    """Get Yahoo Fantasy integration status"""
    return {
        "authenticated": app_data["yahoo_authenticated"],
        "drafted_count": len(app_data["yahoo_drafted_players"]),
        "last_sync": app_data["yahoo_last_sync"],
        "error": app_data["yahoo_auth_error"],
        "config": app_data["yahoo_config"]
    }

@app.post("/api/yahoo/sync")
async def sync_yahoo_endpoint():
    """Manually trigger Yahoo draft data sync"""
    if not await ensure_yahoo_authenticated():
        raise HTTPException(
            status_code=503, 
            detail=f"Yahoo authentication failed: {app_data['yahoo_auth_error']}"
        )
    
    if await sync_yahoo_data():
        return {
            "status": "success",
            "message": "Yahoo data synced successfully",
            "drafted_count": len(app_data["yahoo_drafted_players"]),
            "last_sync": app_data["yahoo_last_sync"]
        }
    else:
        raise HTTPException(status_code=500, detail="Failed to sync Yahoo data")

@app.post("/api/yahoo/authenticate")
async def authenticate_yahoo():
    """Force Yahoo re-authentication"""
    success = await initialize_yahoo_tracker()
    
    if success:
        return {
            "status": "success",
            "message": "Yahoo authentication successful",
            "authenticated": app_data["yahoo_authenticated"]
        }
    else:
        raise HTTPException(
            status_code=500,
            detail=f"Yahoo authentication failed: {app_data['yahoo_auth_error']}"
        )

@app.get("/api/status")
async def get_status():
    """Get current status and data info"""
    return {
        "status": "running",
        "hybrid_count": len(app_data["hybrid_data"]) if app_data["hybrid_data"] else 0,
        "half_ppr_count": len(app_data["half_ppr_data"]) if app_data["half_ppr_data"] else 0,
        "fp_half_ppr_count": len(app_data["fp_half_ppr_data"]) if app_data["fp_half_ppr_data"] else 0,
        "last_updated": app_data["last_updated"],
        "yahoo_authenticated": app_data["yahoo_authenticated"],
        "yahoo_drafted_count": len(app_data["yahoo_drafted_players"]),
        "yahoo_last_sync": app_data["yahoo_last_sync"]
    }

if __name__ == "__main__":
    uvicorn.run(
        "main:app", 
        host="0.0.0.0", 
        port=8000, 
        reload=True,
        log_level="info"
    )
