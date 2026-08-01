import native.buildpython as buildpython
import native.translate as translate
import native.march as march
import native.link as link
import native.assembler as assembler

def aot(_func=None, *, optimize=False, show=True):
    def decorator(pyfunc):
        def wrapper(*args, **kwargs):
            # Step 0: Detect March and figure out regcount
            arch = march.march()
            regcount=0
            if arch=='x86':
                regcount=8
            elif arch=='x64':
                regcount=14
            elif arch=='arm64':
                regcount=30


            # Step 1: Python → IR
            compiler = buildpython.AsmCompiler(regcount)
            compiler.compile(pyfunc)

            # Step 2: Optimize IR if requested
            if optimize:
                compiler.optimize()

            ir_lines = compiler.emitter.dump()

            # Step 4: IR → Assembly
            translated_asm = translate.translate(ir_lines)

            # Step 5: Ensure runtime.s exists and matches arch
            link.ensure_runtime_s(arch)
            runtime_asm = link.get_runtime_s_text(arch)

            # Step 6: Combine runtime + translated assembly
            full_asm = runtime_asm + "\n" + '\n'.join(translated_asm)

            # Step 7: Assembly → Machine code
            if arch == "x64":
                machine_code = assembler.build_x64(full_asm)
            elif arch == "x86":
                machine_code = assembler.build_x86(full_asm)
            elif arch == "arm64":
                machine_code = assembler.build_arm64(full_asm)
            else:
                raise RuntimeError(f"Unsupported architecture: {arch}")

            # Step 8: Show results
            if show:
                print("=== Final Assembly ===")
                print(full_asm)
                print("\n=== Machine Code ===")
                print(machine_code)

            return machine_code
        return wrapper

    if _func is not None and callable(_func):
        return decorator(_func)
    return decorator

def init():
    """ Ensure that the AOT engine does not have to rebuild runtime and etc"""
    link.ensure_runtime_s(march.march())