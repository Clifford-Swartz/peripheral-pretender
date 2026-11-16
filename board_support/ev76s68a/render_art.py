# Copyright (c) 2026 Clifford Swartz. MIT License.
"""Render official rev 3 Gerbers. Requires gerbonara==1.6.3.
Usage: python board_support/ev76s68a/render_art.py PATH_TO_EXTRACTED_GERBERS
Copper/mask/silk/drills are exact source geometry; component bodies are illustrative.
"""
import sys
from pathlib import Path
from gerbonara.layers import LayerStack, DEFAULT_COLORS
from gerbonara.rs274x import GerberFile
from gerbonara.excellon import ExcellonFile
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.pp_web.boards.recolor_board import part_svg

def render(folder):
    p=Path(folder);base='SAME51_Curiosity_Nano_R3.'
    layers={}
    for side,kind,ext in [('top','copper','GTL'),('bottom','copper','GBL'),('top','silk','GTO'),('bottom','silk','GBO'),('top','mask','GTS'),('bottom','mask','GBS'),('top','paste','GTP')]:
        layers[side,kind]=GerberFile.open(p/(base+ext))
    drill=ExcellonFile.open(p/'SAME51_Curiosity_Nano_R3-RoundHoles.TXT')
    stack=LayerStack(layers,drill_pth=drill,board_name='SAM E51 Curiosity Nano R3')
    colors={**DEFAULT_COLORS,'mask':'#a51020df','copper':'#d4b16a','silk':'#eee9de'}
    svg=str(stack.to_pretty_svg(force_bounds=((0,0),(83.82,20.32)),colors=colors))
    svg=svg.replace('background-color:white', 'background-color:transparent')
    # Component centres: official pick-and-place. Body dimensions are illustrative.
    parts=[{'kind':'ic','at_mm':[48.1584,9.906],'size_mm':[9,9]},
           {'kind':'ic','at_mm':[13.13,8.17],'size_mm':[5,5]},
           {'kind':'socket','at_mm':[3.6,10.16],'size_mm':[5,7.7],'pins':[0,0]},
           {'kind':'ic','at_mm':[80.391,10.16],'size_mm':[6.4,6.2]}]
    body='<g transform="translate(0 20.32) scale(1 -1)">'+''.join(part_svg(p) for p in parts)+'</g>'
    svg=svg.replace('</svg>',body+'</svg>')
    (ROOT/'tools/pp_web/boards/ev76s68a/top.svg').write_text(svg,encoding='utf-8',newline='\n')

if __name__=='__main__':render(sys.argv[1])
