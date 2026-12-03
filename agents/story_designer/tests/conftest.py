import os
import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

# Defaults for env-driven thresholds read by the nodes (mirrors .env.example).
os.environ.setdefault("WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD", "3")
os.environ.setdefault("WIND_DOWN_TURN_LIMIT", "3")
os.environ.setdefault("MAX_STORY_TURNS", "30")
os.environ.setdefault("MIN_STORY_TURNS", "15")
