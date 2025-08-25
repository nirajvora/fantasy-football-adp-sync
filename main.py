#!/usr/bin/env python3
"""
FastAPI server for Fantasy Football ADP data
Serves live ADP data with a lightweight UI
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from typing import List, Dict, Any
import asyncio
from contextlib import asynccontextmanager

from adp_sync import scrape_adp_data, url_bank
from adp_data_structure import OrderedPlayerData, create_ordered_data_from_scraped
from yahoo import YahooFantasyDraftTracker, create_oauth_file

# Global data storage
app_data = {
    "hybrid_data": None,
    "half_ppr_data": None,
    "fp_half_ppr_data": None,
    "last_updated": None
}

async def refresh_data():
    """Refresh ADP data from sources"""
    print("Refreshing ADP data...")
    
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
        app_data["last_updated"] = asyncio.get_event_loop().time()
        
        print(f"Data refreshed successfully. Hybrid: {len(hybrid_data)} players, Half-PPR: {len(half_ppr_data)} players, FP Half-PPR: {len(fp_half_ppr_data)} players")
        
    except Exception as e:
        print(f"Error refreshing data: {e}")
        raise

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Load initial data
    await refresh_data()
    yield
    # Shutdown: Clean up if needed
    pass

# Create FastAPI app with lifespan
app = FastAPI(
    title="Fantasy Football ADP Tracker",
    description="Live ADP data from FantasyFootballCalculator.com",
    version="1.0.0",
    lifespan=lifespan
)

@app.get("/", response_class=HTMLResponse)
async def get_ui():
    """Serve the main UI"""
    html_content = """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Fantasy Football ADP Tracker</title>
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
            .refresh-btn {
                background: #28a745;
                color: white;
                border: none;
                padding: 10px 20px;
                border-radius: 4px;
                cursor: pointer;
                margin-bottom: 20px;
                font-size: 14px;
            }
            .refresh-btn:hover {
                background: #218838;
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
                background: #d4edda;
                color: #155724;
                border: 1px solid #c3e6cb;
            }
            .status-undrafted {
                background: #fff3cd;
                color: #856404;
                border: 1px solid #ffeaa7;
            }
            .drafted-player {
                opacity: 0.7;
                background-color: #f8f9fa;
            }
            .drafted-player:hover {
                background-color: #e9ecef;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>Fantasy Football ADP Tracker</h1>
                <p>Live data from FantasyFootballCalculator.com</p>
            </div>
            
            <div class="tabs">
                <button class="tab active" onclick="showTab('hybrid')">Hybrid (Half-PPR + 2QB)</button>
                <button class="tab" onclick="showTab('halfppr')">Half-PPR</button>
                <button class="tab" onclick="showTab('fphalfppr')">Native 2qb + half ppr</button>
            </div>
            
            <div id="hybrid" class="tab-content active">
                <button class="refresh-btn" onclick="refreshData('hybrid')">Refresh Hybrid Data</button>
                <div id="hybrid-status" class="status">Loading...</div>
                <div id="hybrid-table"></div>
            </div>
            
            <div id="halfppr" class="tab-content">
                <button class="refresh-btn" onclick="refreshData('halfppr')">Refresh Half-PPR Data</button>
                <div id="halfppr-status" class="status">Loading...</div>
                <div id="halfppr-table"></div>
            </div>
            
            <div id="fphalfppr" class="tab-content">
                <button class="refresh-btn" onclick="refreshData('fphalfppr')">Refresh Native 2QB + Half PPR Data</button>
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
                    const isDrafted = player.Draft_Status !== 'Undrafted';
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
                            html += `<td class="draft-status-cell">
                                <span class="draft-status ${statusClass}">${value}</span>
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
                    document.getElementById(statusId).textContent = `Last updated: ${lastUpdated} | ${result.count} players`;
                    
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
                    document.getElementById(statusId).textContent = 'Refreshing...';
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
            
            // Load initial data
            document.addEventListener('DOMContentLoaded', function() {
                loadData('hybrid');
                loadData('halfppr');
                loadData('fphalfppr');
                
                // Auto-refresh every 5 minutes
                setInterval(() => {
                    loadData('hybrid');
                    loadData('halfppr');
                    loadData('fphalfppr');
                }, 5 * 60 * 1000);
            });
        </script>
    </body>
    </html>
    """
    return html_content

@app.get("/api/data/{data_type}")
async def get_data(data_type: str):
    """Get ADP data for specified type (hybrid, halfppr, or fphalfppr)"""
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
    
    ordered_list = app_data[data_key].get_ordered_list()
    
    # Add absolute ranking to each player (1-based index)
    for i, player in enumerate(ordered_list):
        player["Absolute_Rank"] = i + 1
    
    return {
        "data": ordered_list,
        "count": len(ordered_list),
        "last_updated": app_data["last_updated"]
    }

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
    """Manually refresh ADP data"""
    try:
        await refresh_data()
        return {
            "status": "success",
            "message": "Data refreshed successfully",
            "last_updated": app_data["last_updated"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to refresh data: {str(e)}")

@app.get("/api/status")
async def get_status():
    """Get current status and data info"""
    return {
        "status": "running",
        "hybrid_count": len(app_data["hybrid_data"]) if app_data["hybrid_data"] else 0,
        "half_ppr_count": len(app_data["half_ppr_data"]) if app_data["half_ppr_data"] else 0,
        "last_updated": app_data["last_updated"]
    }

if __name__ == "__main__":
    uvicorn.run(
        "main:app", 
        host="0.0.0.0", 
        port=8000, 
        reload=True,
        log_level="info"
    )
