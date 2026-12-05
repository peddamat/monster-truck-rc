# Runs the RC car receiver after boot. Kept in main.py (not boot.py) so that
# USB/REPL comes up first and Ctrl-C in the REPL can still stop it.
exec(open('./rccar.py').read())
