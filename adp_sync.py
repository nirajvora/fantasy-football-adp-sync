#!/usr/bin/env python3
"""
Fantasy Football ADP Scraper
Scrapes ADP data from fantasyfootballcalculator.com and converts to JSON
"""

import requests
from bs4 import BeautifulSoup
import json
import sys
from typing import List, Dict, Any
from adp_data_structure import OrderedPlayerData, create_ordered_data_from_scraped

# Move url_bank to module level for import access
url_bank = {
    "2qb": "https://fantasyfootballcalculator.com/adp/2qb",
    "half_ppr": "https://fantasyfootballcalculator.com/adp/half-ppr",
    "2qb_half_ppr": "https://draftwizard.fantasypros.com/football/adp/mock-drafts/overall/2qb-half-10-teams"
}

def scrape_adp_data(url: str, data_source: str) -> Dict[str, Dict[str, Any]]:
    """
    Scrape the ADP table from the given URL and return as dict of dictionaries
    
    Args:
        url: The URL to scrape
        data_source: The data source type ("ffc" or "fp")
        
    Returns:
        Dict of dictionaries containing player ADP data (keyed by player name)
    """
    # Use dedicated FantasyPros function for "fp" data source
    if data_source == "fp":
        return scrape_fantasypros_adp(url)
    
    # Original logic for Fantasy Football Calculator
    try:
        # Send GET request with headers to mimic a browser
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        
        response = requests.get(url, headers=headers)
        response.raise_for_status()  # Raise an exception for bad status codes
        
        # Parse HTML content
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Find the table with class "table adp"
        table = soup.find('table', class_='table adp')
        if not table:
            raise ValueError(f"Could not find table for {data_source}")
        
        # Extract table headers
        header_row = table.find('thead')
        if not header_row:
            header_row = table.find('tr')
            
        headers = []
        if header_row:
            for th in header_row.find_all(['th', 'td']):
                header_text = th.get_text(strip=True)
                headers.append(header_text)
        
        # If no headers found in thead, look for first row
        if not headers:
            first_row = table.find('tr')
            if first_row:
                for cell in first_row.find_all(['th', 'td']):
                    headers.append(cell.get_text(strip=True))
        
        print(f"Found headers: {headers}")
        
        # Extract table data
        data = {}
        tbody = table.find('tbody')
        rows = tbody.find_all('tr') if tbody else table.find_all('tr')[1:]  # Skip header row if no tbody
        
        for row in rows:
            cells = row.find_all(['td', 'th'])
            if len(cells) >= len(headers):  # Ensure we have enough cells
                row_data = {}
                for i, cell in enumerate(cells[:len(headers)]):  # Only take as many cells as headers
                    header = headers[i] if i < len(headers) else f"column_{i}"
                    cell_text = cell.get_text(strip=True)
                    
                    # Try to convert numeric values
                    if cell_text.replace('.', '').replace('-', '').isdigit():
                        try:
                            if '.' in cell_text:
                                row_data[header] = float(cell_text)
                            else:
                                row_data[header] = int(cell_text)
                        except ValueError:
                            row_data[header] = cell_text
                    else:
                        row_data[header] = cell_text
                
                if row_data and 'Name' in row_data:  # Only add non-empty rows with Name field
                    data[row_data['Name']] = row_data
        
        return data
        
    except requests.RequestException as e:
        print(f"Error fetching URL: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error parsing data: {e}")
        sys.exit(1)

def create_hybrid_data(qb2_scraped: Dict, half_ppr_scraped: Dict) -> OrderedPlayerData:
    """
    Create hybrid data: half-PPR without QBs + QBs from 2QB data
    
    Args:
        qb2_scraped: Scraped data from 2QB format
        half_ppr_scraped: Scraped data from half-PPR format
        
    Returns:
        OrderedPlayerData object with hybrid rankings
    """
    # Convert to OrderedPlayerData for efficient operations
    qb2_data = create_ordered_data_from_scraped(qb2_scraped)
    
    # Create hybrid data: half-PPR without QBs + QBs from 2QB data
    hybrid_data = create_ordered_data_from_scraped(half_ppr_scraped)  # Start with half-PPR data
    hybrid_data.drop_players_by_position("QB")  # Remove all QBs from half-PPR
    
    # Get QBs from 2QB data and insert them maintaining their relative order
    qb_players = qb2_data.get_by_position("QB")
    
    # Insert QBs from 2QB data into hybrid_data, maintaining their relative positions
    for qb in qb_players:
        # Find the appropriate insertion point based on # (overall rank)
        qb2_idx = qb.get('#', 0)
        if isinstance(qb2_idx, int) and qb2_idx > 0:
            qb2_idx = qb2_idx - 1  # Convert to 0-based index
        else:
            qb2_idx = 0
        hybrid_data.insert_player(qb, qb2_idx)
    
    return hybrid_data

def scrape_fantasypros_adp(url: str) -> Dict[str, Dict[str, Any]]:
    """
    Dedicated function to scrape FantasyPros ADP data
    
    Args:
        url: The FantasyPros URL to scrape
        
    Returns:
        Dict of dictionaries containing player ADP data (keyed by player name)
    """
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        
        response = requests.get(url, headers=headers)
        response.raise_for_status()
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Find all table rows that contain player data
        # Based on the HTML structure we saw, players are in <tr> elements
        player_rows = soup.find_all('tr', class_=lambda x: x and x.startswith('Pos'))
        
        print(f"Found {len(player_rows)} player rows")
        
        data = {}
        
        for row in player_rows:
            cells = row.find_all('td')
            if len(cells) >= 7:  # Ensure we have enough cells
                try:
                    # Extract data based on the structure we observed
                    position_rank = cells[0].get_text(strip=True)  # e.g., "QB1", "QB2"
                    overall_rank = cells[1].get_text(strip=True)   # e.g., "1", "2"
                    
                    # Player name is in a link within the playerName cell
                    player_link = cells[2].find('a')
                    if player_link:
                        player_name = player_link.get_text(strip=True)
                    else:
                        player_name = cells[2].get_text(strip=True)
                    
                    team_bye = cells[3].get_text(strip=True)       # e.g., "BUF (7)"
                    avg_pick = cells[4].get_text(strip=True)       # e.g., "1.02"
                    high_pick = cells[5].get_text(strip=True)      # e.g., "1.01"
                    low_pick = cells[6].get_text(strip=True)       # e.g., "1.05"
                    
                    if len(cells) >= 9:
                        std_dev = cells[7].get_text(strip=True)    # e.g., "0.79"
                        pct_drafted = cells[8].get_text(strip=True) # e.g., "100%"
                    else:
                        std_dev = ""
                        pct_drafted = ""
                    
                    # Extract position from position_rank (e.g., "QB1" -> "QB")
                    position = ''.join([c for c in position_rank if c.isalpha()])
                    
                    # Extract team from team_bye (e.g., "BUF (7)" -> "BUF")
                    team = team_bye.split()[0] if team_bye else ""
                    
                    # Create player data dict with consistent field names
                    player_data = {
                        '#': int(overall_rank) if overall_rank.isdigit() else 0,
                        'Pick': float(avg_pick) if avg_pick.replace('.', '').isdigit() else 0.0,
                        'Name': player_name,
                        'Pos': position,
                        'Team': team,
                        'Bye': team_bye,
                        'Overall': float(avg_pick) if avg_pick.replace('.', '').isdigit() else 0.0,
                        'Std.Dev': float(std_dev) if std_dev.replace('.', '').isdigit() else 0.0,
                        'High': float(high_pick) if high_pick.replace('.', '').isdigit() else 0.0,
                        'Low': float(low_pick) if low_pick.replace('.', '').isdigit() else 0.0,
                        'TimesDrafted': pct_drafted,
                        'Graph': ''
                    }
                    
                    if player_name:
                        data[player_name] = player_data
                        
                except Exception as e:
                    print(f"Error processing row: {e}")
                    continue
        
        print(f"Successfully extracted {len(data)} players from FantasyPros")
        return data
        
    except Exception as e:
        print(f"Error scraping FantasyPros: {e}")
        return {}

def test_fp_extraction():
    """Test the new FantasyPros extraction function"""
    print("Testing FantasyPros extraction...")
    
    fp_data = scrape_fantasypros_adp(url_bank["2qb_half_ppr"])
    
    print(f"Extracted {len(fp_data)} players")
    
    # Show first few players
    for i, (name, data) in enumerate(fp_data.items()):
        if i < 5:  # Show first 5 players
            print(f"{data['#']}. {name} ({data['Pos']}) - {data['Team']} - ADP: {data['Pick']}")
    
    return fp_data

def main():
    """Main function"""
    print("Testing FantasyPros data extraction...")
    
    # Test the new FantasyPros extraction function
    fp_data = test_fp_extraction()
    
    print("\nScraping ADP data from Fantasy Football Calculator...")
    
    # Scrape data for FFC formats
    print("Fetching 2QB data...")
    qb2_scraped = scrape_adp_data(url_bank["2qb"], "ffc")
    
    print("Fetching Half-PPR data...")
    half_ppr_scraped = scrape_adp_data(url_bank["half_ppr"], "ffc")
    
    print("Creating data structures...")
    
    # Convert to OrderedPlayerData structures
    half_ppr_data = create_ordered_data_from_scraped(half_ppr_scraped)
    fp_half_ppr_data = create_ordered_data_from_scraped(fp_data)
    hybrid_data = create_hybrid_data(qb2_scraped, half_ppr_scraped)
    
    # Print hybrid data with formatted output
    print("\nHybrid Data Rankings:")
    for i, (name, position) in enumerate(hybrid_data.get_name_position_list(), 1):
        print(f"{i}. {name}, {position}")
    
    print("\nFantasyPros Half-PPR Data Rankings:")
    for i, (name, position) in enumerate(fp_half_ppr_data.get_name_position_list(), 1):
        print(f"{i}. {name}, {position}")
    
    return hybrid_data, half_ppr_data, fp_half_ppr_data

if __name__ == "__main__":
    main()
