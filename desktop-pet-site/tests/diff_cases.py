"""
差分测试用例集。

每段代码都只用 petpy 声明支持的语法子集，并且输出必须完全确定——
凡是用到随机的地方都先 random.seed()，避免测试不稳定。

这份文件同时被 run_diff.py（Python 侧）和 petpy_driver.mjs（Node 侧，经 JSON）使用。
"""

CASES = {

"算术与整除取余": """
print(7 / 2)
print(7 // 2)
print(-7 // 2)
print(7 % 3)
print(-7 % 3)
print(7 % -3)
print(2 ** 10)
print(2 ** 0.5)
print(1 + 2 * 3 - 4)
print((1 + 2) * 3)
print(abs(-5))
print(abs(-2.5))
print(round(3.14159, 2))
print(round(2.5))
print(round(0.5))
print(round(1.5))
print(min(3, 1, 2), max(3, 1, 2))
print(sum([1, 2, 3, 4]))
print(divmod(7, 2))
print(divmod(-7, 2))
print(10 / 4)
print(int(3.9), int("42"))
print(float("1.5"))
print(2 ** 62)
""",

"字符串操作": """
s = "Hello"
print(s.upper())
print(s.lower())
print(len(s))
print(s[0], s[-1])
print(s[1:3])
print(s[::-1])
print(s + " " + "World")
print("ab" * 3)
print("a,b,c".split(","))
print("-".join(["a", "b", "c"]))
print("  pad  ".strip())
print("x" in s, "z" in s)
print(s.find("l"))
print(s.replace("l", "L"))
print("42".isdigit(), "4a".isdigit())
print("ha" "ha")
print(len(""))
print("abc".startswith("ab"), "abc".endswith("bc"))
print("A-B".split("-"))
print("count: " + str(s.count("l")))
print("zfill:", "7".zfill(3))
""",

"f-string": """
name = "桌宠"
x = 7
print(f"{name} 有 {x} 帧")
print(f"{x / 2}")
print(f"{{大括号}}")
print(f"{name!r}")
d = {"k": 1}
print(f"字典 {d}")
print(f"表达式 {x * 2 + 1}")
print(f"嵌套 {[x, x + 1]}")
""",

"列表与字典": """
xs = [3, 1, 2]
xs.append(4)
xs.sort()
print(xs)
print(len(xs))
print(xs[0], xs[-1])
print(xs[1:3])
print(sorted([3, 1, 2]))
print(list(reversed([1, 2, 3])))
xs.reverse()
print(xs)
print(xs.pop())
print(xs)
print(xs.count(1), xs.index(2))
print([1, 2] + [3])
print([0] * 3)

d = {"a": 1, "b": 2}
d["c"] = 3
print(d)
print(d["a"])
print(d.get("z"))
print(d.get("z", 0))
print(sorted(d.keys()))
print(sorted(d.values()))
print(len(d))
print("a" in d, "z" in d)
for k, v in sorted(d.items()):
    print(k, "=", v)
d.pop("a")
print(sorted(d.keys()))
""",

"控制流": """
total = 0
for i in range(1, 6):
    total += i
print(total)

i = 0
while i < 5:
    i += 2
print(i)

for i in range(10):
    if i == 2:
        continue
    if i == 5:
        break
    print(i)

for i in range(3):
    for j in range(3):
        if j > i:
            break
        print(i, j)

x = 15
if x < 10:
    print("小")
elif x < 20:
    print("中")
else:
    print("大")

print("是" if x > 10 else "否")

for n in range(3):
    pass
print("done")

for n in range(0, 10, 3):
    print(n)
for n in range(5, 0, -2):
    print(n)

k = 0
while True:
    k += 1
    if k >= 3:
        break
print(k)
""",

"函数与递归": """
def add(a, b=10):
    return a + b

print(add(1))
print(add(1, 2))
print(add(b=5, a=1))

def fact(n):
    if n <= 1:
        return 1
    return n * fact(n - 1)

print(fact(5))

def fib(n):
    a, b = 0, 1
    out = []
    for _ in range(n):
        out.append(a)
        a, b = b, a + b
    return out

print(fib(8))

def stats(xs):
    return min(xs), max(xs), sum(xs) / len(xs)

lo, hi, avg = stats([1, 2, 3, 4])
print(lo, hi, avg)

def collect(*args):
    return len(args)

print(collect(1, 2, 3))

def noret():
    x = 1

print(noret())

def outer(n):
    def inner(k):
        return k * 2
    return inner(n) + 1

print(outer(5))
""",

"类与继承": """
class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y

    def dist(self):
        return (self.x ** 2 + self.y ** 2) ** 0.5

    def __str__(self):
        return f"({self.x}, {self.y})"

p = Point(3, 4)
print(p.x, p.y)
print(p.dist())
print(p)
p.x = 6
print(p.dist())

class Animal:
    def __init__(self, name):
        self.name = name

    def speak(self):
        return "..."

    def intro(self):
        return f"我是 {self.name}，{self.speak()}"

class Dog(Animal):
    def speak(self):
        return "汪汪"

class Cat(Animal):
    def speak(self):
        return "喵"

for a in [Dog("旺财"), Cat("咪咪")]:
    print(a.intro())

print(isinstance(Dog("x"), Animal))
print(isinstance(Dog("x"), Cat))
print(isinstance(1, int), isinstance("a", str), isinstance([], list))
""",

"property 与类属性": """
class Pet:
    kind = "creature"

    def __init__(self, name):
        self._name = name
        self._energy = 100

    @property
    def name(self):
        return self._name

    @property
    def tired(self):
        return self._energy < 30

    def walk(self, cost=10):
        self._energy -= cost
        return self._energy

p = Pet("旺财")
print(p.name)
print(p.kind)
print(p.tired)
print(p.walk())
print(p.walk(70))
print(p.tired)

class Counter:
    total = 0

    def __init__(self):
        self.n = 0

    def inc(self):
        self.n += 1
        return self.n

c = Counter()
print(c.inc(), c.inc())
print(Counter.total)
""",

"随机与模块": """
import random
import math

# 注意：random 模块在两边用的是不同算法（CPython 是梅森旋转，petpy 是 xorshift32），
# 所以只比对「范围内」「可复现」这类结构性性质，不比对具体数值。
random.seed(7)
first = [random.randint(1, 6), random.randint(1, 6), random.randint(1, 100)]
print(1 <= first[0] <= 6, 1 <= first[1] <= 6, 1 <= first[2] <= 100)

random.seed(7)
second = [random.randint(1, 6), random.randint(1, 6), random.randint(1, 100)]
print(first == second)

random.seed(8)
third = [random.randint(1, 6), random.randint(1, 6), random.randint(1, 100)]
print(third != first)

print(math.floor(3.7), math.ceil(3.2))
print(round(math.sqrt(2), 6))
print(math.pi > 3.14)
print(round(math.pi, 5))
""",

"枚举与状态机": """
from enum import Enum

class State(Enum):
    IDLE = 1
    WALK = 2
    DRAG = 3

print(State.IDLE)
print(State.WALK.value)
print(State.DRAG.name)

class Machine:
    def __init__(self):
        self.state = State.IDLE
        self.history = []

    def to(self, new):
        self.history.append(str(self.state) + "->" + str(new))
        self.state = new
        return self.state

m = Machine()
print(m.state)
m.to(State.WALK)
m.to(State.IDLE)
print(m.state)
print(m.history)
""",

"边界与异常": """
xs = []
print(len(xs))

a = [1, 2, 3]
b = a
b.append(4)
print(a)

print(1 == 1.0, True == 1)
print("abc" < "abd")
print([1, 2] < [1, 3])
t = (1, 2)
print(t[0], len(t))

n = None
print(n is None)
print(bool(0), bool(1), bool(""), bool("x"), bool([]), bool([1]))

big = 2 ** 40
print(big)
x, y = 1, 2
x, y = y, x
print(x, y)

print(-1 not in [1, 2])
print([1, 2, 3][-1])
print([1, 2, 3][0:2])
print((1, 2) + (3,))
print(len((1,)))
print(0.1 + 0.2)
print(3 == 3.0)
""",

"模拟桌宠行为逻辑": """
class PetBrain:
    def __init__(self):
        self.state = "IDLE"
        self.facing = 1
        self.x = 0

    def decide(self, tick):
        if self.state == "IDLE" and tick % 3 == 0:
            self.state = "WALK"
        elif self.state == "WALK" and tick % 3 == 2:
            self.state = "IDLE"
        return self.state

    def step(self, screen_width):
        if self.state != "WALK":
            return self.x
        self.x += 2 * self.facing
        if self.x <= 0:
            self.facing = 1
            self.x = 0
        elif self.x >= screen_width:
            self.facing = -1
            self.x = screen_width
        return self.x

brain = PetBrain()
for tick in range(9):
    st = brain.decide(tick)
    pos = brain.step(10)
    print(tick, st, pos)
""",

"帧动画参数计算": """
def frame_index(elapsed, fps, frames, mode):
    if fps <= 0:
        return 0
    idx = int(elapsed * fps)
    if mode == "loop":
        return idx % frames
    if mode == "once":
        return min(idx, frames - 1)
    if mode == "pingpong":
        period = 2 * frames - 2
        if period <= 0:
            return 0
        k = idx % period
        return k if k < frames else period - k
    return 0

for e in [0, 0.1, 0.25, 0.5, 0.75, 1.0]:
    print(e, frame_index(e, 4, 4, "loop"), frame_index(e, 4, 4, "once"), frame_index(e, 4, 4, "pingpong"))
""",

# 这一组专门盯「块内赋值会不会留在作用域里」——
# Python 的 if/for/while 不创建新作用域，变量出了块依然可用
"块作用域": """
x = 0
if True:
    x = 1
print(x)

y = 0
for i in range(3):
    y = y + i
print(y)
print(i)

for j in range(5):
    if j == 2:
        found = j
print(found)

k = 0
while k < 2:
    inside = "yes"
    k += 1
print(inside)

total = 0
for n in [1, 2, 3]:
    if n == 2:
        continue
    total += n
print(n, total)

msg = ""
for c in "abc":
    msg += c
    if c == "b":
        break
print(msg, c)
""",

}
