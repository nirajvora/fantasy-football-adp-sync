#!/usr/bin/env python3
"""
Yahoo Fantasy Draft Tracker

This script connects to the Yahoo Fantasy API to retrieve all drafted players
from your fantasy league. Useful for tracking picks during a live draft.

Requirements:
- yahoo_fantasy_api package: pip install yahoo_fantasy_api
- yahoo_oauth package: pip install yahoo_oauth  
- .env file with CLIENT_ID and CLIENT_SECRET
"""

import os
import time
from typing import List, Dict, Optional
from dotenv import load_dotenv
from yahoo_oauth import OAuth2
import yahoo_fantasy_api as yfa


class YahooFantasyDraftTracker:
    """Class to track drafted players in Yahoo Fantasy leagues."""
    
    def __init__(self, league_id: Optional[str] = None, sport: str = 'nfl', year: Optional[int] = None):
        """
        Initialize the draft tracker.
        
        Args:
            league_id: Optional league ID. If not provided, will use the first available league.
            sport: Sport type (nfl, mlb, nba, nhl). Default is 'nfl'.
            year: Year for the league. If not provided, uses current year.
        """
        # Load environment variables
        load_dotenv()
        
        self.client_id = os.getenv('CLIENT_ID')
        self.client_secret = os.getenv('CLIENT_SECRET')
        
        if not all([self.client_id, self.client_secret]):
            raise ValueError("Missing required environment variables CLIENT_ID and CLIENT_SECRET. Check your .env file.")
        
        self.league_id = league_id
        self.sport = sport.lower()
        self.year = year or 2025  # Default to 2024, adjust as needed
        
        self.oauth = None
        self.game = None
        self.league = None
        
    def authenticate(self):
        """Authenticate with Yahoo Fantasy API using OAuth2."""
        try:
            oauth_file = 'oauth2.json'
            
            if os.path.exists(oauth_file):
                # Use existing OAuth file
                print("Using existing OAuth2 credentials...")
                self.oauth = OAuth2(None, None, from_file=oauth_file)
            else:
                # For first-time authentication, we need to create the file structure manually
                print("Setting up first-time authentication...")
                
                # Create initial oauth2.json with just the client credentials
                import json
                oauth_data = {
                    "consumer_key": self.client_id,
                    "consumer_secret": self.client_secret
                }
                
                with open(oauth_file, 'w') as f:
                    json.dump(oauth_data, f)
                
                print("Created initial OAuth2 file. Starting authentication flow...")
                print("A browser window will open for Yahoo authentication.")
                
                # Now create OAuth2 object with the file
                self.oauth = OAuth2(None, None, from_file=oauth_file)
            
            # Check if token is valid, if not it will trigger the authentication flow
            if not self.oauth.token_is_valid():
                print("Token invalid or missing. Starting interactive authentication...")
                # This will open browser and prompt for authorization
                self.oauth.refresh_access_token()
            
            print("OAuth2 authentication successful!")
            
            # Initialize the game object
            self.game = yfa.Game(self.oauth, self.sport)
            
            # Get league IDs for the specified year
            print(f"Fetching {self.sport.upper()} leagues for {self.year}...")
            available_leagues = self.game.league_ids(year=self.year)
            
            if not available_leagues:
                raise ValueError(f"No leagues found for {self.sport} in {self.year}")
            
            print(f"Found {len(available_leagues)} league(s): {available_leagues}")
            
            # If no league_id provided, use the first available league
            if not self.league_id:
                self.league_id = available_leagues[0]
                print(f"Using league ID: {self.league_id}")
            
            # Initialize league object
            self.league = self.game.to_league(self.league_id)
            
            # Get league info to confirm connection
            league_info = self.league.settings()
            print(f"Successfully connected to league: {league_info.get('name', 'Unknown')}")
            print("Authentication complete!")
            
        except Exception as e:
            raise ConnectionError(f"Failed to authenticate: {str(e)}")
    
    def get_drafted_players_via_taken(self) -> List[Dict]:
        """
        Get all drafted players using League.taken_players() method.
        
        Returns:
            List of dictionaries containing basic player information
        """
        if not self.game:
            raise RuntimeError("Must authenticate first. Call authenticate() method.")
        
        try:
            print("Using League.taken_players() method...")
            # Recreate league object to bypass caching
            self.league = self.game.to_league(self.league_id)
            taken_players = self.league.taken_players()
            
            drafted_players = []
            for player in taken_players:
                # Player name is directly available as a string
                full_name = player.get('name', 'Unknown Player')
                
                # Handle positions
                eligible_positions = player.get('eligible_positions', [])
                if isinstance(eligible_positions, list):
                    position_str = ', '.join(eligible_positions)
                    primary_pos = eligible_positions[0] if eligible_positions else 'Unknown'
                else:
                    position_str = str(eligible_positions)
                    primary_pos = str(eligible_positions)
                
                player_info = {
                    'player_id': player.get('player_id'),
                    'name': full_name,
                    'position': position_str,
                    'primary_position': primary_pos,
                }
                drafted_players.append(player_info)
            
            print(f"Retrieved {len(drafted_players)} players via taken_players()")
            return drafted_players
            
        except Exception as e:
            raise RuntimeError(f"Failed to retrieve players via taken_players(): {str(e)}")
    
    def get_drafted_player_names(self) -> List[str]:
        """
        Get just the names of drafted players using the fastest method.
        Perfect for live draft tracking - just a simple list of taken players.
        
        Returns:
            List of player names
        """
        players = self.get_drafted_players_via_taken()
        return [player['name'] for player in players]
    
    
    def print_simple_drafted_players(self, players: List[Dict]):
        """
        Print drafted players in a simple list format.
        
        Args:
            players: List of player dictionaries
        """
        if not players:
            print("No drafted players found.")
            return
        
        print(f"\n{'='*60}")
        print(f"DRAFTED PLAYERS - {len(players)} total")
        print(f"{'='*60}")
        
        # Sort players alphabetically by name
        sorted_players = sorted(players, key=lambda x: x['name'])
        
        for player in sorted_players:
            pos_display = player.get('primary_position', 'N/A')
            draft_info = ""
            if 'draft_pick' in player:
                draft_info = f" (Pick {player['draft_pick']})"
            print(f"{player['name']:<30} {pos_display:<8}{draft_info}")
    
    def get_league_info(self) -> Dict:
        """Get basic league information."""
        if not self.league:
            raise RuntimeError("Must authenticate first. Call authenticate() method.")
        
        try:
            return self.league.settings()
        except Exception as e:
            raise RuntimeError(f"Failed to retrieve league info: {str(e)}")


def create_oauth_file():
    """Helper function to provide guidance on OAuth setup."""
    oauth_file = 'oauth2.json'
    if not os.path.exists(oauth_file):
        print("OAuth2 file not found. Setting up interactive authentication...")
        print("\nIMPORTANT: Make sure you have:")
        print("1. A Yahoo Developer app created at https://developer.yahoo.com/apps/create/")
        print("2. Your CLIENT_ID and CLIENT_SECRET in the .env file")
        print("3. Your app configured with 'oob' or 'https://localhost:8080' as redirect URI")
        print("\nThe authentication process will:")
        print("- Open a browser window to Yahoo")
        print("- Ask you to log in and authorize your app")
        print("- Create oauth2.json file for future use")
        return False
    return True


def main():
    """Main function for testing the script."""
    try:
        # Check for OAuth file
        if not create_oauth_file():
            print("\nStarting authentication process...")
        
        # Initialize tracker - adjust sport and year as needed
        # Common years: NFL 2024 season, MLB 2024, etc.
        tracker = YahooFantasyDraftTracker(sport='nfl', league_id='461.l.1323858', year=2025)
        
        # Authenticate
        print("Authenticating with Yahoo Fantasy API...")
        tracker.authenticate()

        print(tracker.get_drafted_player_names())
            
    except Exception as e:
        print(f"Error: {str(e)}")
        print("\nTroubleshooting tips:")
        print("1. Make sure your .env file has CLIENT_ID and CLIENT_SECRET")
        print("2. Verify your Yahoo Developer App is set up correctly")
        print("3. Check that you have access to the specified league")
        print("4. Try deleting oauth2.json to re-authenticate")
        return 1
    
    return 0


if __name__ == "__main__":
    exit(main())
