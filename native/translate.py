import native.march as march

REG_MAP_X64 = {
    "r0": "rax",
    "r1": "rbx",
    "r2": "rcx",
    "r3": "rdx",
    "r4": "rsi",
    "r5": "rdi",
    "r6": "r8",
    "r7": "r9",
    "r8": "r10",
    "r9": "r11",
    "r10": "r12",
    "r11": "r13",
    "r12": "r14",
    "r13": "r15",
	# r14 removed to avoid using rsp
	
    # r15 reserved for future use
}

class Translator:
	def __init__(self):
			self.arch = march.march()

	def translate_line(self, ir_line: str) -> str:
			"""
			Translate a single IR instruction into native assembly
			depending on the detected architecture.
			"""
			if self.arch == 'x64':
				return self._translate_x64(ir_line)
			elif self.arch == 'x86':
				raise NotImplementedError("x86 arch not supported yet")
				return self._translate_x86(ir_line)
			elif self.arch == 'arm64':
				return self._translate_arm64(ir_line)
			else:
				raise NotImplementedError(f"Unsupported architecture: {self.arch}")

	def _translate_x64(self, ir_line: str) -> str:
			tokens = ir_line.strip().split()
			if not tokens:
				return ""

			op = tokens[0]
			args = [a.strip(",") for a in tokens[1:]]

			# --- Control flow ---
			if op == "jmp":
				return f"jmp {args[0]}"
			if op == "call":
				return f"call {args[0]}"
			if op == "ret":
				return "ret"
			if op == "jge":
				return f"jge {args[0]}"
			if op == "jle":
				return f"jle {args[0]}"
			if op == "jg":
				return f"jg {args[0]}"
			if op == "je":
				return f"je {args[0]}"
			if op == "jl":
				return f"jl {args[0]}"
			if op == "jg":
				return f"jg {args[0]}"

			# --- Compare ---
			if op == "cmp":
				# cmp rX, rY
				reg1 = REG_MAP_X64[args[0]]
				reg2 = REG_MAP_X64[args[1]]
				return f"cmp {reg1}, {reg2}"

			# --- Data movement / arithmetic ---
			if op == "ldi":
				# ldi rX, imm
				reg = REG_MAP_X64[args[0]]
				imm = args[1]
				return f"mov {reg}, {imm}"

			if op in ("add", "sub", "mul"):
				out = REG_MAP_X64[args[0]]
				left = REG_MAP_X64[args[1]]
				right = REG_MAP_X64[args[2]]
				lines = []
				if out != left:
					lines.append(f"mov {out}, {left}")
				mnemonic = {"add": "add", "sub": "sub", "mul": "imul"}[op]
				lines.append(f"{mnemonic} {out}, {right}")
				return "\n".join(lines)


			if op == "div":
				out = REG_MAP_X64[args[0]]
				left = REG_MAP_X64[args[1]]
				right = REG_MAP_X64[args[2]]
				lines = []
				lines.append(f"mov rax, {left}")
				lines.append("xor rdx, rdx")
				lines.append(f"idiv {right}")
				if out != "rax":
					lines.append(f"mov {out}, rax")
				return "\n".join(lines)

			# --- Bitwise / shift ops (3-operand form) ---
			if op in ("shl", "shr", "and", "or", "xor"):
				out = REG_MAP_X64[args[0]]
				left = REG_MAP_X64[args[1]]
				right = REG_MAP_X64[args[2]]
				lines = []
				if out != left:
					lines.append(f"mov {out}, {left}")
				mnemonic = {
					"shl": "shl",
					"shr": "shr",
					"and": "and",
					"or":  "or",
					"xor": "xor",
				}[op]
				lines.append(f"{mnemonic} {out}, {right}")
				return "\n".join(lines)

			# --- Memory ops with immediate addresses ---
			if op == "ld":
				# ld rX, [imm]
				dest = REG_MAP_X64[args[0]]
				imm = args[1]
				return f"mov {dest}, [{imm}]"

			if op == "st":
				# st [imm], rX
				imm = args[0]
				val = REG_MAP_X64[args[1]]
				return f"mov [{imm}], {val}"
			
            			# --- Core mov ---
			if op == "mov":
				# mov rX, rY
				dst = REG_MAP_X64[args[0]]
				src = REG_MAP_X64[args[1]]
				return f"mov {dst}, {src}"

			# --- Pseudo exception ops ---
			if op == "call_top_exception_handler":
				# Pseudo: jump into runtime exception dispatcher
				return "call __runtime__call_top_exception_handler"

			if op == "push_exception":
				# push_exception <label>
				label = args[0]
				return f"call __runtime__push_exception_{label}"

			if op == "pop_exception":
				# pop most recent handler
				return "call __runtime__pop_exception"

			# --- External call ---
			if op == "callext":
				# callext <funcname>
				funcname = args[0]
				return f"call __runtime__{funcname}"

			# Fallback: just comment the IR
			return f"; [unhandled x64] {ir_line}"





	def _translate_x86(self, ir_line: str) -> str:
			# TODO: implement IR → x86 assembly mapping
			return f"; [x86] {ir_line}"

		# --- ARM64 translator ---
	def _translate_arm64(self, ir_line: str) -> str:
			tokens = ir_line.strip().split()
			if not tokens:
				return ""

			op = tokens[0]
			args = [a.strip(",") for a in tokens[1:]]

			# Map IR r0-r30 to ARM64 x0-x30
			REG_MAP_ARM64 = {
				f"r{i}": f"x{i}" for i in range(30)
			}

			# --- Control flow ---
			if op == "jmp":
				return f"b {args[0]}"
			if op == "call":
				return f"bl {args[0]}"
			if op == "ret":
				return "ret"
			if op == "je":
				return f"beq {args[0]}"
			if op == "jg":
				return f"bgt {args[0]}"
			if op == "jge":
				return f"bge {args[0]}"
			if op == "jle":
				return f"ble {args[0]}"
						# --- Arithmetic ops (3-operand form) ---
			if op in ("add", "sub", "mul"):
				out = REG_MAP_ARM64[args[0]]
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				mnemonic = {
					"add": "add",
					"sub": "sub",
					"mul": "mul"  # ARM64 has mul out, left, right
				}[op]
				return f"{mnemonic} {out}, {left}, {right}"

			if op == "div":
				# div rX, rY, rZ => out = left / right
				out = REG_MAP_ARM64[args[0]]
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				# ARM64 has udiv/sdiv. We'll use signed division (sdiv).
				return f"sdiv {out}, {left}, {right}"

			# --- Compare ---
			if op == "cmp":
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				return f"cmp {left}, {right}"

			# --- Extra control flow ---
			if op == "jl":
				return f"blt {args[0]}"
			
            			# --- Bitwise / shift ops (3-operand form) ---
			if op in ("and", "or", "xor"):
				out = REG_MAP_ARM64[args[0]]
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				mnemonic = {
					"and": "and",
					"or":  "orr",
					"xor": "eor",
				}[op]
				return f"{mnemonic} {out}, {left}, {right}"

			if op == "shl":
				# shl rX, rY, rZ => out = left << right
				out = REG_MAP_ARM64[args[0]]
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				# ARM64 shift by register requires using LSL with a variable shift
				return f"lsl {out}, {left}, {right}"

			if op == "shr":
				# shr rX, rY, rZ => out = left >> right (logical shift)
				out = REG_MAP_ARM64[args[0]]
				left = REG_MAP_ARM64[args[1]]
				right = REG_MAP_ARM64[args[2]]
				return f"lsr {out}, {left}, {right}"
						# --- Memory ops with immediate addresses ---
			if op == "ld":
				# ld rX, imm  => load from [imm] into rX
				dest = REG_MAP_ARM64[args[0]]
				imm = args[1]
				return f"ldr {dest}, [{imm}]"

			if op == "st":
				# st imm, rX  => store rX into [imm]
				imm = args[0]
				src = REG_MAP_ARM64[args[1]]
				return f"str {src}, [{imm}]"

			# --- Core mov ---
			if op == "mov":
				# mov rX, rY
				dst = REG_MAP_ARM64[args[0]]
				src = REG_MAP_ARM64[args[1]]
				return f"mov {dst}, {src}"

			# --- External call ---
			if op == "callext":
				# callext <funcname>
				funcname = args[0]
				return f"bl __runtime__{funcname}"

			# --- Pseudo exception ops ---
			if op == "call_top_exception_handler":
				return "bl __runtime__call_top_exception_handler"

			if op == "push_exception":
				label = args[0]
				return f"bl __runtime__push_exception_{label}"

			if op == "pop_exception":
				return "bl __runtime__pop_exception"
			return f"; [arm64] {ir_line}"

def translate(ir_lines):
		"""
		Translate a list of IR instructions into native assembly.
		"""
		t = Translator()
		asm_lines = []
		for line in ir_lines:
			asm_lines.append(t.translate_line(line))
		return asm_lines