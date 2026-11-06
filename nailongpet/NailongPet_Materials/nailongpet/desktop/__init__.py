"""desktop base 模块（奶龙桌宠外壳）。

对外只暴露一个类：

    from nailongpet.desktop import PetWindow
    pet = PetWindow()
"""
from .pet_window import PetWindow

__all__ = ["PetWindow"]
