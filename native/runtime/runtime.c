#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

#define MAX_EXCEPTION_DEPTH 64
#define INPUT_BUFFER_SIZE 256

// Exception handler stack
static void* exception_stack[MAX_EXCEPTION_DEPTH];
static int exception_top = -1;

// Push a new exception handler address
__attribute__((used, externally_visible)) void __runtime__push_exception_handler(const void* handler) {
	if (exception_top >= MAX_EXCEPTION_DEPTH - 1) {
		fprintf(stderr, "Exception stack overflow\n");
		exit(1);
	}
	exception_stack[++exception_top] = (void*)handler;
}

// Pop the most recent exception handler
__attribute__((used, externally_visible)) void __runtime__pop_exception() {
	if (exception_top < 0) {
		fprintf(stderr, "Exception stack underflow\n");
		exit(1);
	}
	exception_top--;
}

// Call the top exception handler
__attribute__((used, externally_visible)) void __runtime__call_top_exception_handler() {
	if (exception_top < 0) {
		fprintf(stderr, "Unhandled exception\n");
		exit(1);
	}
	void (*handler)() = (void (*)())exception_stack[exception_top];
	handler();
}

// Print an integer
__attribute__((used, externally_visible)) void __runtime__print_int(int value) {
	printf("%lld\n", (long long)value);
}

// Read a line of input from stdin
__attribute__((used)) int __runtime__input() {
	int value;
	if (scanf("%d", &value) != 1) {
		fprintf(stderr, "Failed to read integer input\n");
		exit(1);
	}
	return value;
}

// Convert string to int
__attribute__((used)) int __runtime__int(int v) {
	return v;
}