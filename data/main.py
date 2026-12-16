import os
import requests
from dotenv import load_dotenv

load_dotenv()

url = os.getenv("URL_API")
token = os.getenv("FOOTBALL_DATA_TOKEN")

#PL-АПЛ BL1-Бундеслига SA-Серия А FL1-Лига 1 PD-Ла Лига
leagues=["PL", "BL1", "SA", "FL1", "PD"]
headers={'X-Auth-Token': token}
for league in leagues:
    response = requests.get(f"{url}/{league}/matches", headers=headers)
    data = response.json()
    matches = []
    last_match = data['matches'][0]['season']['currentMatchday']
    for match in data['matches']:
        if match['matchday'] == last_match + 1:
            match_info = {
                'id': match['id'],
                'season_id': match['season']['id'],
                'competition_code': match['competition']['code'],
                'matchday': match['matchday'],
                'status': match['status'],
                'home_team': match['homeTeam']['name'],
                'away_team': match['awayTeam']['name'],
                'date': match['utcDate']
                }
            matches.append(match_info)
print(matches)