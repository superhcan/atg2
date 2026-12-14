import os
import sys

# Gör projektets rot importerbar (src.data....) när pytest körs från valfri mapp
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
