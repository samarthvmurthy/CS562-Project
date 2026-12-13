"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/errors.py
Purpose: The one error type the engine raises for bad user input.
"""


class PhiError(Exception):
    """Raised when the Phi input is invalid. The message is shown to the user as is."""
