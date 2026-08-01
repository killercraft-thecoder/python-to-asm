# test.py

from native import to_assembly,init

class StaticClassMonster:
    @staticmethod
    def bruh():
        print(42)

@to_assembly
def main():
    StaticClassMonster.bruh()

init()
main()