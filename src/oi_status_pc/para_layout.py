# SPDX-License-Identifier: GPL-3.0-only
"""Persistent positions for PARA spaces and their topics."""
import json
from itertools import count
from math import sqrt


PREFIX = 'para-graph-position:'
HEX_DIRECTIONS = ((1,0),(0,1),(-1,1),(-1,0),(0,-1),(1,-1))


def setting_key(node):
    return PREFIX + json.dumps(node, ensure_ascii=False, separators=(',', ':'))


def ring(radius):
    x,y=0,-radius
    for dx,dy in HEX_DIRECTIONS:
        for _ in range(radius):
            yield x,y
            x+=dx
            y+=dy


def screen_point(cell, spacing):
    x,y=cell
    return spacing*(x+y/2),spacing*sqrt(3)*y/2


def distance(a,b):
    x,y=a[0]-b[0],a[1]-b[1]
    return max(abs(x),abs(y),abs(x+y))


class ParaLayout:
    def __init__(self, db):
        self.db=db
        self.cells={}
        self.groups={}
        for key,value in db.execute("SELECT key,value FROM pc_setting WHERE key GLOB ?",(PREFIX+'*',)):
            kind,cell=json.loads(value)
            node=tuple(json.loads(key[len(PREFIX):]))
            self.cells[node]=tuple(cell)
            self.groups[node]=kind

    def order(self,node):
        cell=self.cells.get(node)
        return (0,distance(cell,(0,0)),cell) if cell else (1,0,(0,0))

    def place(self, group, nodes, related):
        nodes=list(nodes)
        occupied={cell for node,cell in self.cells.items() if self.groups[node]==group}
        missing=[node for node in nodes if node not in self.cells]
        placed={node for node in self.cells if self.groups[node]==group}
        writes=[]
        while missing:
            # Lay out the strongest available relationships first. When adding to an
            # existing graph only the new coordinates are written.
            node=max(missing,key=lambda key:(
                sum(weight for peer,weight in related.get(key,{}).items() if peer in placed),
                sum(related.get(key,{}).values()),
            ))
            missing.remove(node)
            neighbors=[(self.cells[peer],weight) for peer,weight in related.get(node,{}).items()
                       if peer in placed]
            if neighbors:
                center=max(neighbors,key=lambda item:item[1])[0]
                candidates={(center[0]+dx,center[1]+dy) for radius in (1,2,3)
                            for dx,dy in ring(radius)}
                free=candidates-occupied-{(0,0)}
            else:
                free=set()
            if free:
                cell=min(free,key=lambda candidate:(
                    sum(weight*distance(candidate,peer) for peer,weight in neighbors),
                    distance(candidate,(0,0)),candidate,
                ))
            else:
                cell=next(cell for radius in count(1) for cell in self.slots(radius) if cell not in occupied)
            self.cells[node]=cell
            self.groups[node]=group
            occupied.add(cell)
            placed.add(node)
            writes.append((setting_key(node),json.dumps((group,cell))))
        if writes:
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO pc_setting(key,value) VALUES (?,?)",writes)
                for key,_ in writes:
                    group,cell=json.loads(self.db.execute('SELECT value FROM pc_setting WHERE key=?',(key,)).fetchone()[0])
                    node=tuple(json.loads(key[len(PREFIX):]))
                    self.cells[node]=tuple(cell)
                    self.groups[node]=group
        return {node:self.cells[node] for node in nodes}

    @staticmethod
    def slots(radius):
        cells=list(ring(radius))
        if radius==1:
            return [cells[i] for i in (0,2,4,1,3,5)]
        return cells
