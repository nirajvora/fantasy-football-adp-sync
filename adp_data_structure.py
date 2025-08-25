"""
Optimal data structure for ADP data with fast lookup and order preservation
"""

class OrderedPlayerData:
    """
    Data structure that maintains both fast O(1) lookup and original table order
    """
    
    def __init__(self, player_list=None):
        self.data = {}  # player_name -> player_data
        self.order = []  # maintains original order by player names
        
        if player_list:
            for player in player_list:
                name = player.get('Name')
                if name:
                    # Initialize draft status if not present
                    if 'Draft_Status' not in player:
                        player['Draft_Status'] = 'Undrafted'
                    self.data[name] = player
                    self.order.append(name)
    
    def get_player(self, name):
        """O(1) lookup by player name"""
        return self.data.get(name)
    
    def get_by_index(self, index):
        """Get player by their original table index"""
        if 0 <= index < len(self.order):
            name = self.order[index]
            return self.data[name]
        return None
    
    def pop_player(self, name):
        """Remove player by name, maintaining order"""
        if name in self.data:
            player = self.data.pop(name)
            self.order.remove(name)
            return player
        return None
    
    def pop_by_index(self, index):
        """Remove player by index, maintaining order"""
        if 0 <= index < len(self.order):
            name = self.order.pop(index)
            return self.data.pop(name)
        return None
    
    def insert_player(self, player, index=None):
        """Insert player at specific index or end"""
        name = player.get('Name')
        if not name:
            return False
            
        # Remove if already exists
        if name in self.data:
            self.order.remove(name)
        
        # Initialize draft status if not present
        if 'Draft_Status' not in player:
            player['Draft_Status'] = 'Undrafted'
        
        self.data[name] = player
        
        if index is None:
            self.order.append(name)
        else:
            self.order.insert(index, name)
        return True
    
    def get_by_position(self, position):
        """Get all players of a certain position (QB, RB, WR, TE)"""
        position = position.upper()
        if position not in ['QB', 'RB', 'WR', 'TE']:
            return []
        
        return [self.data[name] for name in self.order 
                if self.data[name].get('Pos', '').upper() == position]
    
    def drop_players_by_position(self, position):
        """Drop all players of a certain position while maintaining relative draft order"""
        position = position.upper()
        if position not in ['QB', 'RB', 'WR', 'TE']:
            return []
        
        dropped_players = []
        names_to_remove = []
        
        # Find all players of this position
        for name in self.order:
            if self.data[name].get('Pos', '').upper() == position:
                dropped_players.append(self.data[name])
                names_to_remove.append(name)
        
        # Remove them from both data structures
        for name in names_to_remove:
            self.data.pop(name)
            self.order.remove(name)
        
        return dropped_players
    
    def add_draft_status_to_all(self):
        """Add Draft_Status field to all players if not present (defaults to 'Undrafted')"""
        for name in self.order:
            if 'Draft_Status' not in self.data[name]:
                self.data[name]['Draft_Status'] = 'Undrafted'
    
    def update_draft_status(self, player_name, status):
        """Update draft status for a specific player"""
        if player_name in self.data:
            self.data[player_name]['Draft_Status'] = status
            return True
        return False
    
    def get_drafted_players(self):
        """Get all players that have been drafted"""
        return [self.data[name] for name in self.order 
                if self.data[name].get('Draft_Status', 'Undrafted') == 'Drafted']
    
    def get_undrafted_players(self):
        """Get all players that are still undrafted"""
        return [self.data[name] for name in self.order 
                if self.data[name].get('Draft_Status', 'Undrafted') == 'Undrafted']
    
    def get_ordered_list(self):
        """Return players in original table order"""
        return [self.data[name] for name in self.order]
    
    def __len__(self):
        return len(self.order)
    
    def __iter__(self):
        """Iterate in original order"""
        for name in self.order:
            yield self.data[name]

# Example usage:
def create_ordered_data_from_scraped(scraped_dict):
    """Convert your current dict format to OrderedPlayerData"""
    # Since dict order is preserved in Python 3.7+, we can use the dict items
    player_list = list(scraped_dict.values())
    return OrderedPlayerData(player_list)