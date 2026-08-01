import inspect
import sys
import ast
from textwrap import dedent
from typing import Any,Optional,LiteralString

class TranslateError(Exception):
	"""Base class for all translation-related errors."""
	pass


class ForError(TranslateError):
	"""Raised when a for-loop cannot be translated properly."""
	pass


class LabelError(TranslateError):
	"""Raised when there is a problem generating or resolving labels."""
	pass


class NotSupportedError(TranslateError):
	"""Raised when a Python feature is not supported by this compiler subset."""
	pass


class NameCollisionError(TranslateError):
	"""Raised when two symbols collide after name mangling."""
	pass

class OORError(TranslateError):
	""" Raised when out of GPRs"""
	pass

# ----------------------------
# Emitter: lines + label tracking
# ----------------------------
class Emitter:
	def __init__(self) -> None:
		self.lines = []
		self.label_counter = 0

	def emit(self, line) -> None:
		self.lines.append(line)

	def label(self, name=None) -> str | Any:
		if name is None:
			name = self.new_label("L")
		self.lines.append(f"{name}:")
		return name

	def new_label(self, prefix="L") -> str:
		name = f"{prefix}{self.label_counter}"
		self.label_counter += 1
		return name

	def dump(self) -> LiteralString:
		return "\n".join(self.lines)
	
		# In your Emitter or instruction helpers
	def push_exception(self, label: str) -> None:
		self.emit(f"push_exception {label}")

	def pop_exception(self) -> None:
		self.emit("pop_exception")

	def call_top_handler(self) -> None:
		# Calls the most recent handler label on the global stack
		self.emit("call_top_exception_handler")

	def program_terminate_label(self) -> str:
		return "program_terminate"


# ----------------------------
# Register allocator (r0..r9) + spills
# ----------------------------
class RegAlloc:
	def __init__(self,regcount=10) -> None:
		self.regcount = regcount
		self.REG_NAMES= [f"r{i}" for i in range(self.regcount)]  # Example:r0–r9
		self.var2reg = {}
		self.reg_used = {r: False for r in self.REG_NAMES}
		self.mem_slots = {}
		self.spilled_vars = set()

		# Free list for temporaries (deterministic order)
		self.free_temps = [r for r in self.REG_NAMES]
		self.temp_in_use = set()


	# ------------------------
	# Variable allocation
	# ------------------------
	def get_reg_for_write(self, var) -> Any:
		if var in self.var2reg and self.var2reg[var] is not None:
			return self.var2reg[var]

		if self.free_temps:
			reg = self.free_temps.pop(0)
			self.reg_used[reg] = True
			self.var2reg[var] = reg
			return reg

		self.spill(var)
		return None

	def get_reg_for_read(self, var, emitter):
		if var in self.var2reg and self.var2reg[var] is not None:
			return self.var2reg[var]
		if var in self.spilled_vars:
			reg = self.checkout_temp()
			emitter.emit(f"ldr {reg}, {self.mem_slots[var]}")
			return reg
		return self.get_reg_for_write(var)

	def spill(self, var):
		if var not in self.mem_slots:
			self.mem_slots[var] = f"mem_{var}"
		self.var2reg[var] = None
		self.spilled_vars.add(var)

	def store_if_spilled(self, var, src_reg, emitter):
		if var in self.spilled_vars:
			emitter.emit(f"st {self.mem_slots[var]}, {src_reg}")

	# ------------------------
	# Temporary registers
	# ------------------------
	def checkout_temp(self):
		if self.free_temps:
			reg = self.free_temps.pop(0)
			self.temp_in_use.add(reg)
			return reg
		raise OORError("Out of GPRs for Checkout")

	def release_temp(self, reg):
		if reg in self.temp_in_use:
			self.temp_in_use.remove(reg)
			if not self.reg_used.get(reg, False):
				self.free_temps.append(reg)
				self.free_temps.sort(key=lambda r: int(r[1:]))

	def find_free(self) -> str | None:
		"""
		Return the name of a free register (r1–r10 for example) if one is available,
		otherwise None.
		"""
		for reg, used in self.reg_used.items():
			if not used:
				return reg
		raise OORError("No Free Registers")

	# ------------------------
	# Constants
	# ------------------------
	def scratch_const(self, emitter, value):
		"""
		Allocate a temporary register, load an immediate constant into it,
		and return the register name.
		"""
		reg = self.checkout_temp()
		emitter.emit(f"ldi {reg}, {value}")
		return reg
	
class LabelManager:
	"""
	Deterministic, function-scoped label generator.
	Produces stable labels of the form: <func>.<prefix><index>
	Also provides canonical entry/exit labels.
	"""

	def __init__(self, func_name: str):
		if not isinstance(func_name, str) or not func_name:
			raise ValueError("func_name must be a non-empty string.")
		self._func = func_name
		self._counter = 0

	def make(self, prefix: str = "L") -> str:
		"""
		Create a new label with the given prefix.
		The index is monotonically increasing per function.
		Example: func.L0, func.L1, func.B2 (if prefix='B'), etc.
		"""
		if not isinstance(prefix, str) or not prefix:
			raise ValueError("prefix must be a non-empty string.")
		name = f"{self._func}.{prefix}{self._counter}"
		self._counter += 1
		return name
	
	def makeloop(self,name:str = "",prefix:str = "L"):
		"""
		Create a new label with the given prefix.
		The index is monotonically increasing per function.
		Example: func.L0, func.L1, func.B2 (if prefix='B'), etc.
		"""
		if not isinstance(prefix, str) or not prefix:
			raise ValueError("prefix must be a non-empty string.")
		name = f"{name}.{prefix}{self._counter}"
		self._counter += 1
		return name

	def entry(self) -> str:
		"""
		Canonical entry label for the function.
		"""
		return f"{self._func}_entry"

	def exit(self) -> str:
		"""
		Canonical exit label for the function.
		"""
		return f"{self._func}_exit"

	@property
	def function(self) -> str:
		"""
		The function name associated with this label manager.
		"""
		return self._func

	@property
	def count(self) -> int:
		"""
		Number of labels generated so far for this function.
		"""
		return self._counter


# ----------------------------
# Compiler: Python AST -> assembly
# ----------------------------
class AsmCompiler(ast.NodeVisitor):
	def __init__(self,regcount=10):
		# Each compiler instance has its own emitter and register allocator
		self.emitter = Emitter()
		self.regcount = regcount
		self.regs = RegAlloc(regcount)
		# Collect function definitions so we can distinguish internal vs external calls
		self.func_defs = {}
		self.func_symbols = {} # name -> (entry_label, exit_label)
		self.loop_stack = []   # stack of (loop_label, end_label) for break/continue
		self._root_functions:set[str] = set()


	def compile(self, obj):
		module = sys.modules[obj.__module__]
		mod_src = inspect.getsource(module)
		mod = ast.parse(dedent(mod_src))

		# Reset registries
		self.func_defs.clear()
		self.func_symbols.clear()
		self.static_props = {}

		for n in mod.body:
			if isinstance(n, ast.FunctionDef):
				# Top-level function
				self.func_defs[n.name] = n
				self.func_symbols[n.name] = (f"{n.name}_entry", f"{n.name}_exit")

			elif isinstance(n, ast.ClassDef):
				class_name = n.name
				for item in n.body:
					if isinstance(item, ast.FunctionDef):
						# Mangle: ClassName_methodName_method
						mangled = f"{class_name}_{item.name}_method"
						self.func_defs[mangled] = item
						self.func_symbols[mangled] = (f"{mangled}_entry", f"{mangled}_exit")

					elif isinstance(item, ast.Assign):
						# Static property → global variable
						for target in item.targets:
							if isinstance(target, ast.Name):
								varname = f"{class_name}_{target.id}"
								self.static_props[varname] = item.value
								self.emitter.emit(f"; static property {varname}")
								val_reg = self._expr_to_reg(item.value, LabelManager(varname))
								self.emitter.emit(f"st {varname}, {val_reg}")
								self.regs.release_temp(val_reg)

		# Compile all functions (top-level and class methods)
		for fname, fdef in self.func_defs.items():
			self.compile_function(fdef, fname)

		return self.emitter.dump()

	def compile_function(self, fdef: ast.FunctionDef, fname: str):
		labels = LabelManager(fname)
		self.regs = RegAlloc(self.regcount)

		entry_label, exit_label = self.func_symbols[fname]
		self.emitter.label(entry_label)

		# Assign parameters
		for i, arg in enumerate(fdef.args.args, start=1):
			param_name = arg.arg
			if 1 <= i <= 4:
				reg = f"r{i}"
				self.regs.var2reg[param_name] = reg
				self.regs.reg_used[reg] = True
			else:
				slot = f"{fname}_arg{i}"
				self.regs.spilled_vars.add(param_name)
				self.regs.mem_slots[param_name] = slot

		for stmt in fdef.body:
			self.visit_with_labels(stmt, labels)

		self.emitter.label(exit_label)
		self.emitter.emit("ret")

	# ------------------------
	# Statements
	# ------------------------
	def visit_Assign(self, node: ast.Assign,labels):
		# Single target only
		target = node.targets[0]

		if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
			varname = f"{target.value.id}_{target.attr}"
			if varname in self.static_props:
				val_reg = self._expr_to_reg(node.value, labels)
				self.emitter.emit(f"st {varname}, {val_reg}")
				self.regs.release_temp(val_reg)
				return

		dest_name = self._name_of(target)

		dest_reg = self.regs.get_reg_for_write(dest_name)
		value_reg = self._expr_to_reg(node.value,labels)

		if dest_reg is None:
			# Result in value_reg; store to memory
			self.regs.store_if_spilled(dest_name, value_reg, self.emitter)
		else:
			if value_reg != dest_reg:
				self.emitter.emit(f"mov {dest_reg}, {value_reg}")
			self.regs.store_if_spilled(dest_name, dest_reg, self.emitter)

	def visit_AugAssign(self, node: ast.AugAssign, labels):
		# Handle augmented assignment like x += y
		target = node.target
		dest_name = self._name_of(target)

		# Try to get a register for the destination
		dest_reg = self.regs.get_reg_for_write(dest_name)
		value_reg = self._expr_to_reg(node.value, labels)

		# If no register is allocated, load from memory (bigger form)
		if dest_reg is None:
			dest_reg = self.regs.get_reg_for_read(dest_name, self.emitter)

		# Map AST operator to IR instruction
		op_map = {
			ast.Add: "add",
			ast.Sub: "sub",
			ast.Mult: "mul",
			ast.Div: "div",
			ast.Mod: "mod",
			ast.BitAnd: "and",
			ast.BitOr: "or",
			ast.BitXor: "xor",
			ast.LShift: "shl",
			ast.RShift: "shr",
		}

		op_type = type(node.op)
		if op_type not in op_map:
			raise NotImplementedError(f"Unsupported AugAssign operator: {op_type}")

		# Emit the smallest possible form: in-place update
		if dest_reg is not None:
			self.emitter.emit(f"{op_map[op_type]} {dest_reg}, {dest_reg}, {value_reg}")
		else:
			# Fallback: compute into value_reg and move back
			temp_reg = self.regs.checkout_temp()
			self.emitter.emit(f"{op_map[op_type]} {temp_reg}, {dest_reg}, {value_reg}")
			self.emitter.emit(f"mov {dest_reg}, {temp_reg}")
			self.regs.release_temp(temp_reg)

		# Release the RHS temporary register
		self.regs.release_temp(value_reg)

		# Store back if spilled
		self.regs.store_if_spilled(dest_name, dest_reg, self.emitter)

	def visit_Expr(self, node: ast.Expr, labels: LabelManager):
		if isinstance(node.value, ast.Call):
			self._emit_call(node.value, labels)

	def visit_Return(self, node: ast.Return, labels: LabelManager):
		if node.value is not None:
			r = self._expr_to_reg(node.value, labels)
			if r != "r0":
				self.emitter.emit(f"; mov {r} into r0 for return")
				self.emitter.emit(f"mov r0, {r}")
			self.regs.release_temp(r)
		self.emitter.emit("ret")

	def visit_If(self, node: ast.If, labels: LabelManager):
		else_label = labels.make("L")
		end_label = labels.make("L")

		# Pass labels explicitly
		self._branch_on_condition(node.test, else_label, labels, invert=False)

		for s in node.body:
			self.visit_with_labels(s, labels)
		self.emitter.emit(f"jmp {end_label}")

		self.emitter.label(else_label)
		for s in node.orelse:
			self.visit_with_labels(s, labels)
		self.emitter.label(end_label)

	def visit_While(self, node: ast.While, labels: LabelManager):
		start = labels.make("L")
		end = labels.make("L")

		self.emitter.label(start)

		# Pass labels explicitly
		self._branch_on_condition(node.test, end, labels, invert=True)

		for s in node.body:
			self.visit_with_labels(s, labels)
		self.emitter.emit(f"jmp {start}")
		self.emitter.label(end)
	
	def visit_For(self, node, labels):
		# Only support: for <var> in range(...)
		if not (
			isinstance(node.iter, ast.Call)
			and isinstance(node.iter.func, ast.Name)
			and node.iter.func.id == "range"
		):
			raise ForError("Only for-loops over range() are supported.")

		# Extract range arguments
		args = node.iter.args
		if len(args) == 1:
			start_expr = ast.Constant(value=0)
			stop_expr = args[0]
			step_expr = ast.Constant(value=1)
		elif len(args) == 2:
			start_expr, stop_expr = args
			step_expr = ast.Constant(value=1)
		elif len(args) == 3:
			start_expr, stop_expr, step_expr = args
		else:
			raise ForError("range() with 1–3 args supported only.")

		# Labels
		loop_label = labels.makeloop("for")
		body_label = labels.makeloop("for.body")
		end_label = labels.makeloop("for.end")
		neg_label = labels.makeloop("for.neg")

		# Push loop context for break/continue
		self.loop_stack.append((loop_label, end_label))

		# Prepare registers
		start_reg = self._expr_to_reg(start_expr, labels)  # i = start
		step_reg = self._expr_to_reg(step_expr, labels)    # step
		stop_reg = self._expr_to_reg(stop_expr, labels)    # stop

		# Initialize induction variable
		self._store_var(node.target.id, start_reg) # type: ignore
		self.regs.release_temp(start_reg)

		# Comment with textual form of range args
		arg_nodes = [start_expr, stop_expr, step_expr]
		arg_texts = [ast.unparse(a) if a is not None else "" for a in arg_nodes]
		self.emitter.emit(f"; start of for in range({', '.join(arg_texts)})")

		# Begin loop
		self.emitter.label(loop_label)

		# Load current i
		iv_reg = self._load_var(node.target.id)

		# Compare i vs stop
		self.emitter.emit(f"cmp {iv_reg}, {stop_reg}")

		# Determine step sign
		zero_reg = self.regs.checkout_temp()
		self.emitter.emit("; check if step < 0 → negative-step branch")
		self.emitter.emit(f"ldi {zero_reg}, 0")
		self.emitter.emit(f"cmp {step_reg}, {zero_reg}")
		self.emitter.emit(f"jl {neg_label}")  # if step < 0 → neg branch

		# Positive step: exit when i >= stop
		self.emitter.emit("; positive step: exit when i >= stop")
		self.emitter.emit(f"jge {end_label}")
		self.emitter.emit(f"jmp {body_label}")

		# Negative step: exit when i <= stop
		self.emitter.label(neg_label)
		self.emitter.emit("; negative step: exit when i <= stop")
		self.emitter.emit(f"jle {end_label}")

		# Body
		self.emitter.label(body_label)
		for stmt in node.body:
			self.visit_with_labels(stmt, labels)

		# Induction update: i += step
		self.emitter.emit("; i += step")
		self.emitter.emit(f"add {iv_reg}, {iv_reg}, {step_reg}")
		self._store_var(node.target.id, iv_reg)

		# Back edge
		self.emitter.emit(f"jmp {loop_label}")

		# Exit
		self.emitter.label(end_label)

		# Release temps
		self.regs.release_temp(step_reg)
		self.regs.release_temp(stop_reg)
		self.regs.release_temp(iv_reg)
		self.regs.release_temp(zero_reg)
		
		# Pop Loop context
		self.loop_stack.pop()

	def visit_Try(self, node, labels):
		# Generate unique labels
		except_label = labels.makeloop("except")     # e.g., except.L0
		try_end_label = labels.makeloop("try.end")   # e.g., try.end.L1

		# Prevent Optmizer from removing needed labels
		self._root_functions.add(except_label)
		self._root_functions.add(try_end_label)

		# Push handler before try body
		self.emitter.emit("; add this execption handler to handle if a raise occurs.")
		self.emitter.push_exception(except_label)

		# Lower the try body
		for stmt in node.body:
			self.visit_with_labels(stmt, labels)

		# Normal exit: pop handler and jump over except
		self.emitter.emit("; remove except handler from stack.")
		self.emitter.pop_exception()
		self.emitter.emit("; jump over except handler and contiue normal code execution")
		self.emitter.emit(f"jmp {try_end_label}")

		# Except block begins; first instruction: pop to avoid self re-entry
		self.emitter.label(except_label)
		self.emitter.emit("; __keep_block")
		self.emitter.emit("; advoid self-calling")
		self.emitter.pop_exception()

		# Optional: capture/inspect an exception code/type register if you add one
		# Lower the except handlers
		# Support only the first handler for now; others can be matched by type later
		if node.handlers:
			# Only basic 'except:' or 'except SomeError:' patterns for now
			h = node.handlers[0]
			# If there is an 'as name', bind it (future feature)
			# if h.name: self._store_var(h.name, <exception_info_reg>)
			for stmt in h.body:
				self.visit_with_labels(stmt, labels)

		# Finally block (optional): execute regardless of raise or normal flow
		if getattr(node, "finalbody", None):
			for stmt in node.finalbody:
				self.visit_with_labels(stmt, labels)

		# End of try/except
		self.emitter.label(try_end_label)

	def visit_Raise(self, node, labels):
		# Optional: encode exception type/message into a register or global
		# Example (future): exc_type = ast.unparse(node.exc) if node.exc else "RuntimeError"
		# self.emitter.emit(f"set_exception_type \"{exc_type}\"")
		# if node.cause: self.emitter.emit(f"set_exception_msg \"{ast.unparse(node.cause)}\"")

		# Transfer control to the most recent handler
		self.emitter.emit("; __keep_block")
		self.emitter.call_top_handler()

	def visit_Break(self, node, labels):
		if not self.loop_stack:
			raise SyntaxError("break outside loop")
		_, end_label = self.loop_stack[-1]
		self.emitter.emit("; break loop")
		self.emitter.emit(f"jmp {end_label}")
	
	def visit_Continue(self, node, labels):
		if not self.loop_stack:
			raise SyntaxError("continue outside loop")
		loop_label, _ = self.loop_stack[-1]
		self.emitter.emit("; continue loop")
		self.emitter.emit(f"jmp {loop_label}")

	def optimize(self):
		"""
		Multi-pass optimizer with conservative constant propagation, arithmetic folding,
		dead code removal, jump threading, and interprocedural constant inlining.
		"""
		lines = getattr(self.emitter, "lines", [])
		changed = True

		def is_label(line):
			return isinstance(line, str) and line.endswith(":")

		def parse(instr):
			if not isinstance(instr, str):
				return "", []
			parts = instr.replace(",", "").split()
			if not parts:
				return "", []
			return parts[0], parts[1:]

		def fold_op(op, c1, c2):
			if op == "add": return c1 + c2
			if op == "sub": return c1 - c2
			if op == "mul": return c1 * c2
			if op == "div":
				if c2 == 0:
					raise ZeroDivisionError("constant folding div by zero")
				return c1 // c2
			if op == "idiv":
				if c2 == 0:
					raise ZeroDivisionError("consant folding idiv by zero")
				return c1 // c2
			return None
 
		def block_bounds(ls):
			bounds = []
			start = 0
			for i, ln in enumerate(ls):
				if i == 0 and is_label(ln):
					start = i
				if is_label(ln) and i != start:
					bounds.append((start, i))
					start = i
				if isinstance(ln, str) and ln.startswith(("jmp", "ret", "halt","call")):
					bounds.append((start, i + 1))
					start = i + 1
			if start < len(ls):
				bounds.append((start, len(ls)))
			return bounds

		def propagate_constants_in_block(block):
			consts = {}
			out = []
			i = 0
			while i < len(block):
				ln = block[i]
				op, args = parse(ln)

				if op == "ldi" and len(args) == 2:
					reg, c = args
					try:
						consts[reg] = int(c)
					except (ValueError, TypeError):
						consts.pop(reg, None)
					out.append(ln)
					i += 1
					continue

				if op in ("add", "sub", "mul", "div","idiv") and len(args) == 3:
					dest, rA, rB = args
					cA = consts.get(rA)
					cB = consts.get(rB)
					if cA is not None and cB is not None:
						val = fold_op(op, cA, cB)
						out.append(f"ldi {dest}, {val}")
						consts[dest] = val
						i += 1
						continue
					consts.pop(dest, None)
					out.append(ln)
					i += 1
					continue

				if op == "mov" and len(args) == 2:
					dest, src = args
					if src in consts:
						consts[dest] = consts[src]
					else:
						consts.pop(dest, None)
					out.append(ln)
					i += 1
					continue

				if op and len(args) >= 1:
					consts.pop(args[0], None)
				out.append(ln)
				i += 1

			return out

		def remove_unreachable(ls):
			out = []
			i = 0
			while i < len(ls):
				ln = ls[i]
				out.append(ln)
				if isinstance(ln, str) and ln.startswith(("jmp", "ret", "halt","call")):
					j = i + 1
					while j < len(ls) and not is_label(ls[j]):
						if "__keep_block" in ls[j]:
							break
						j += 1
					if j > i + 1:
						i = j
						continue
				i += 1
			return out

		def remove_dead_labels(ls):
			targets = set()
			for ln in ls:
				op, args = parse(ln)
				if op in ("jmp", "jl", "jge", "jle", "jg", "je", "jne", "call"):
					if args:
						targets.add(args[-1])

			func_entries = {entry for (entry, exit_) in getattr(self, "func_symbols", {}).values()}
			roots = getattr(self, "_root_functions", set())
			keep_labels = targets | func_entries | roots

			out = []
			for ln in ls:
				if is_label(ln):
					lab = ln[:-1]
					if lab not in keep_labels:
						continue
				out.append(ln)
			return out

		def thread_jumps(ls):
			out = []
			i = 0
			while i < len(ls):
				ln = ls[i]
				if isinstance(ln, str) and ln.startswith("jmp") and i + 1 < len(ls) and is_label(ls[i + 1]):
					_, args = parse(ln)
					if args:
						target = args[0]
						label_index = {l[:-1]: k for k, l in enumerate(ls) if is_label(l)}
						if target in label_index:
							tidx = label_index[target]
							if tidx + 1 < len(ls) and isinstance(ls[tidx + 1], str) and ls[tidx + 1].startswith("jmp"):
								out.append(ls[tidx + 1])
								i += 1
								continue
				out.append(ln)
				i += 1
			return out

		def fold_constant_functions(ls):
			"""
			Detect only trivial constant functions:
			  entry_label:
			    ldi r0, <int>
			    ret
			"""
			if not isinstance(ls, list):
				return {}

			label_to_idx = {ln[:-1]: i for i, ln in enumerate(ls) if is_label(ln)}
			const_funcs = {}

			for fname, entry_exit in getattr(self, "func_symbols", {}).items():
				if not isinstance(entry_exit, tuple) or len(entry_exit) != 2:
					continue
				entry, exit_ = entry_exit
				if entry not in label_to_idx:
					continue

				start = label_to_idx[entry] + 1
				end = len(ls)
				for j in range(start, len(ls)):
					if is_label(ls[j]):
						end = j
						break

				body = [ln for ln in ls[start:end] if isinstance(ln, str) and ln.strip()]
				if len(body) != 2:
					continue

				op1, args1 = parse(body[0])
				op2, args2 = parse(body[1])

				if op1 != "ldi" or len(args1) != 2 or args1[0] != "r0":
					continue
				try:
					val = int(args1[1])
				except (ValueError, TypeError):
					continue
				if op2 != "ret":
					continue

				const_funcs[entry] = val

			return const_funcs

		def inline_constant_calls(ls, const_funcs):
			if not const_funcs:
				return ls
			out = []
			for ln in ls:
				if isinstance(ln, str) and ln.startswith("call "):
					op, args = parse(ln)
					if args and args[0] in const_funcs:
						out.append(f"; replace call to {args[0]} with direct result")
						out.append(f"ldi r0, {const_funcs[args[0]]}")
						continue
				out.append(ln)
			return out

		while changed:
			changed = False

			new_lines = []
			for (bstart, bend) in block_bounds(lines):
				block = lines[bstart:bend]
				folded = propagate_constants_in_block(block)
				if folded != block:
					changed = True
				new_lines.extend(folded)
			lines = new_lines

			new_lines = remove_unreachable(lines)
			if new_lines != lines:
				changed = True
				lines = new_lines

			new_lines = thread_jumps(lines)
			if new_lines != lines:
				changed = True
				lines = new_lines

			new_lines = remove_dead_labels(lines)
			if new_lines != lines:
				changed = True
				lines = new_lines

			const_funcs = fold_constant_functions(lines)
			if const_funcs:
				inlined = inline_constant_calls(lines, const_funcs)
				if inlined != lines:
					changed = True
					lines = inlined

		self.emitter.lines = lines
	# ------------------------
	# Condition lowering
	# ------------------------
	def _branch_on_condition(self, test, false_label: str, labels: LabelManager, invert: bool = False):
		"""
		Emit compare + conditional branch sequence.
		- test: an AST expression (usually ast.Compare)
		- false_label: label to jump to if condition is false
		- labels: LabelManager for current function
		- invert: if True, invert the sense of the branch
		"""
		# Handle simple binary comparisons
		if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
			left = test.left
			op = test.ops[0]
			right = test.comparators[0]

			# Always pass labels through
			l_sym, l_is_mem = self._operand_reg_or_mem(left, labels)
			r_sym, r_is_mem = self._operand_reg_or_mem(right, labels)

			if not l_is_mem and not r_is_mem:
				self.emitter.emit(f"cmp {l_sym}, {r_sym}")
			elif not l_is_mem and r_is_mem:
				self.emitter.emit(f"cmpm {l_sym}, {r_sym}")
			else:
				# Fallback: evaluate both into registers
				lr = self._expr_to_reg(left, labels)
				rr = self._expr_to_reg(right, labels)
				self.emitter.emit(f"cmp {lr}, {rr}")
				self.regs.release_temp(lr)
				self.regs.release_temp(rr)

			branch = self._branch_opcode_for_compare(op, invert)
			self.emitter.emit(f"{branch} {false_label}")
			return

		# Fallback: truthiness check
		reg = self._expr_to_reg(test, labels)
		zero = self.regs.scratch_const(self.emitter, 0)
		self.emitter.emit("; truthiness check")
		self.emitter.emit(f"cmp {reg}, {zero}")
		branch = "je" if not invert else "jne"
		self.emitter.emit(f"{branch} {false_label}")
		self.regs.release_temp(reg)
		self.regs.release_temp(zero)

	def _branch_opcode_for_compare(self, op, invert):
		# False-path branches:
		# - Eq: false if != -> jne ; invert flips
		# - NotEq: false if == -> je
		# - Lt: false if >= -> jb for true, so false is js (jump if smaller)? Given set:
		#   jb (jump if bigger), js (jump if smaller)
		# We interpret:
		#   jb: branch when left > right
		#   js: branch when left < right
		# Equal handled by je/jne.
		if isinstance(op, ast.Eq):
			return "jne" if not invert else "je"
		if isinstance(op, ast.NotEq):
			return "je" if not invert else "jne"
		if isinstance(op, ast.Lt):
			# condition false when left >= right -> branch if (left > right) or (left == right)
			# We only have jb and je; approximate by jb first, then je chain is handled via structure.
			return "jb" if not invert else "js"
		if isinstance(op, ast.Gt):
			# condition false when left <= right
			return "js" if not invert else "jb"
		if isinstance(op, ast.Lt):
			# false when left > right
			return "jb" if not invert else "js"
		if isinstance(op, ast.GtE):
			# false when left < right
			return "js" if not invert else "jb"
		if isinstance(op,ast.GtE):
			return "jge" if not invert else "jle"
		if isinstance(op,ast.Lt):
			return "jle" if not invert else "jge"
		return "jne" if not invert else "je"

	# ------------------------
	# Expressions
	# ------------------------
	def _expr_to_reg(self, expr, labels: LabelManager):
		"""
		Evaluate an expression into a register.
		Returns the register name holding the result.
		"""
		# Constants
		if isinstance(expr, ast.Constant) and isinstance(expr.value, (int, float)):
			return self.regs.scratch_const(self.emitter, expr.value)

		# Variable reference
		if isinstance(expr, ast.Name):
			return self.regs.get_reg_for_read(expr.id, self.emitter)

		# Binary operations
		if isinstance(expr, ast.BinOp):
			left = self._expr_to_reg(expr.left, labels)
			right = self._expr_to_reg(expr.right, labels)
			out = self.regs.checkout_temp()

			if isinstance(expr.op, ast.Add):
				self.emitter.emit(f"add {out}, {left}, {right}")
			elif isinstance(expr.op, ast.Sub):
				self.emitter.emit(f"sub {out}, {left}, {right}")
			elif isinstance(expr.op, ast.Mult):
				self.emitter.emit(f"mul {out}, {left}, {right}")
			elif isinstance(expr.op, ast.Div):
				self.emitter.emit(f"div {out}, {left}, {right}")
			elif isinstance(expr.op, ast.FloorDiv):
				self.emitter.emit(f"idiv {out}, {left}, {right}")
			elif isinstance(expr.op, ast.BitAnd):
				self.emitter.emit(f"and {out}, {left}, {right}")
			elif isinstance(expr.op, ast.BitOr):
				self.emitter.emit(f"or {out}, {left}, {right}")
			elif isinstance(expr.op, ast.BitXor):
				self.emitter.emit(f"xor {out}, {left}, {right}")
			elif isinstance(expr.op,ast.LShift):
				self.emitter.emit(f"shl {out}, {left}, {right}")
			elif isinstance(expr.op,ast.RShift):
				self.emitter.emit(f"shr {out}, {left}, {right}")
			else:
				self.emitter.emit(f"mov {out}, {left}")

			# Release temps if they were temporaries
			self.regs.release_temp(left)
			self.regs.release_temp(right)
			return out

		# Unary minus
		if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.USub):
			val = self._expr_to_reg(expr.operand, labels)
			out = self.regs.checkout_temp()
			zero = self.regs.scratch_const(self.emitter, 0)
			self.emitter.emit(f"sub {out}, {zero}, {val}")
			self.regs.release_temp(val)
			self.regs.release_temp(zero)
			return out

		# Function call: emit call/callext, result in r0
		if isinstance(expr, ast.Call):
			self._emit_call(expr, labels)
			out = self.regs.checkout_temp()
			self.emitter.emit(f"mov {out}, r0")
			return out

		# Fallback: load 0
		return self.regs.scratch_const(self.emitter, 0)

	# ------------------------
	# Operands for cmp/cmpm
	# ------------------------
	def _operand_reg_or_mem(self, node, labels: LabelManager):
		"""
		Return (symbol, is_mem) for use in cmp/cmpm.
		- If it's a variable in a register, return (reg, False).
		- If it's spilled, return (mem_symbol, True).
		- If it's a constant, load into a temp register.
		- Otherwise, evaluate expression into a temp register.
		"""
		if isinstance(node, ast.Name):
			if node.id in self.regs.spilled_vars:
				return self.regs.mem_slots[node.id], True
			reg = self.regs.get_reg_for_read(node.id, self.emitter)
			return reg, False

		if isinstance(node, ast.Constant):
			r = self.regs.scratch_const(self.emitter, node.value)
			return r, False

		# Complex expression: evaluate into a register
		r = self._expr_to_reg(node, labels)
		return r, False

	# ------------------------
	# Calls
	# ------------------------
	def _emit_call(self, call: ast.Call, labels: LabelManager):
		"""
		Two-phase calling convention setup to prevent register reuse issues:
		1) Evaluate all arguments into temporaries (left-to-right).
		2) Move temps into r1–r4 (or spill slots) in a separate pass.
		"""
		name = self._call_name(call.func)

		# Phase 1: evaluate all args into temporaries, keep them alive
		arg_temps = []
		for arg in call.args:
			reg_val = self._expr_to_reg(arg, labels)
			arg_temps.append(reg_val)

		# Phase 2: place into ABI locations
		for i, reg_val in enumerate(arg_temps, start=1):
			if 1 <= i <= 4:
				target_reg = f"r{i}"
				if reg_val != target_reg:
					self.emitter.emit(f"mov {target_reg}, {reg_val}")
			else:
				spill_slot = f"{name}_arg{i}"
				self.emitter.emit(f"; move spilled argument to memory")
				self.emitter.emit(f"st {spill_slot}, {reg_val}")

		# Release temps after all moves/stores are done
		for reg_val in arg_temps:
			self.regs.release_temp(reg_val)

		# Emit call (internal vs external)
		if name in self.func_symbols:
			entry_label, _ = self.func_symbols[name]
			self.emitter.emit(f"; {entry_label}()")
			self.emitter.emit(f"call {entry_label}")
		else:
			self.emitter.emit(f"; {name}()")
			self.emitter.emit(f"callext {name}")

	def _call_name(self, func_node):
		if isinstance(func_node, ast.Name):
			return func_node.id
		elif isinstance(func_node, ast.Attribute):
			# ClassName.method → ClassName_method_method
			if isinstance(func_node.value, ast.Name):
				return f"{func_node.value.id}_{func_node.attr}_method"
			return func_node.attr
		return "unknown"

	# ------------------------
	# Utilities
	# ------------------------
	def _name_of(self, target):
		if isinstance(target, ast.Name):
			return target.id
		raise NotImplementedError("Only simple variable assignment targets supported (no tuples, subscripts, attributes).")

	def _load_var(self, name: str) -> str:
		"""
		Load the value of a variable into a register.
		If the variable is already in a register, return that register.
		If it is spilled, emit a load into a fresh temp register.
		"""
		# Variable in register
		if name in self.regs.var2reg:
			return self.regs.var2reg[name]

		# Variable spilled to memory
		if name in self.regs.mem_slots:
			out = self.regs.checkout_temp()
			slot = self.regs.mem_slots[name]
			self.emitter.emit(f"; load spilled var from memory")
			self.emitter.emit(f"ld {out}, {slot}")
			return out

		# Not seen before → allocate a slot
		slot = f"var_{name}"
		self.regs.mem_slots[name] = slot
		out = self.regs.checkout_temp()
		self.emitter.emit(f"; load var {name} from memory")
		self.emitter.emit(f"ld {out}, {slot}")
		return out


	def _store_var(self, name: str, reg: str):
		"""
		Store a register value into a variable.
		If the variable is assigned to a register, move into it.
		Otherwise, spill to memory.
		"""
		# Variable already bound to a register
		if name in self.regs.var2reg:
			target_reg = self.regs.var2reg[name]
			if reg != target_reg:
				self.emitter.emit(f"; mov var {name} from register {target_reg} to reg {reg}")
				self.emitter.emit(f"mov {target_reg}, {reg}")
			return

		# Variable spilled to memory
		if name in self.regs.mem_slots:
			slot = self.regs.mem_slots[name]
			self.emitter.emit(f"; write to spilled varible in memory")
			self.emitter.emit(f"st {slot}, {reg}")
			return

		# First assignment: try to allocate a free register
		free = self.regs.find_free()
		if free:
			self.regs.var2reg[name] = free
			self.regs.reg_used[free] = True
			if reg != free:
				self.emitter.emit(f"; store var {name} into register.")
				self.emitter.emit(f"mov {free}, {reg}")
		else:
			# No free register → spill
			slot = f"var_{name}"
			self.regs.mem_slots[name] = slot
			self.emitter.emit(f"; store var {name} into memory.")
			self.emitter.emit(f"st {slot}, {reg}")
	def visit_with_labels(self, node, labels: LabelManager):
		"""
		Dispatch a node visit, always passing along the current LabelManager.
		Ensures all visit_* methods that need labels receive them.
		"""
		method = getattr(self, f"visit_{type(node).__name__}", None)
		if method is None:
			raise NotImplementedError(f"Unsupported node type: {type(node).__name__}")
		return method(node, labels)

# ----------------------------
# Public decorator
# ----------------------------
def to_assembly(_func=None, *, optimize=False, show=True, main_function=None) -> Any:
	"""
	Decorator that can be used as @to_assembly or @to_assembly(optimize=True, main_function="driver").
	"""
	def decorator(func_or_module):
		def wrapper(*args, **kwargs):
			compiler = AsmCompiler()
			compiler.compile(func_or_module)

			# Mark main function as root if specified
			if main_function and main_function in compiler.func_symbols:
				entry, exit_ = compiler.func_symbols[main_function]
				compiler._root_functions = getattr(compiler, "_root_functions", set())
				compiler._root_functions.add(entry)

			if optimize:
				compiler.optimize()

			asm = compiler.emitter.dump()
			if show:
				print(asm)
			return asm
		return wrapper

	if _func is not None and callable(_func):
		return decorator(_func)
	return decorator